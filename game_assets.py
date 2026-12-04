"""Read one version of the game's presentation assets per process."""
from dataclasses import dataclass
from functools import cache
from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath
import re
import struct
from zlib import crc32, decompressobj, error as ZlibError


ROOT = Path(__file__).resolve().parent
MANIFESTS = ('assets/game-assets.json', 'assets/game-assets.previous.json')
UNIT_TYPES = ('operator', 'summon', 'enemy', 'device', 'npc')
_ID = re.compile(r'[A-Za-z0-9_#.-]{1,128}')
_NATIVE_OWNER = re.compile(r'(?:char|token|enemy|trap|npc)_[A-Za-z0-9_.-]{1,123}')
_SUFFIX = re.compile(r'[/\\]')
_ATLAS_JSON_MAX_DEPTH = 64  # System.Text.Json default used by WPF when binding the index.
_PNG_COLOR_TYPES = {0: (1, (1, 2, 4, 8, 16)), 2: (3, (8, 16)), 3: (1, (1, 2, 4, 8)),
                    4: (2, (8, 16)), 6: (4, (8, 16))}
_PNG_ADAM7 = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4),
              (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2))


def _unique_keys(pairs):
    values = {}
    for key, value in pairs:
        if key in values:
            raise ValueError(f'duplicate asset key: {key}')
        values[key] = value
    return values


def _reject_json_constant(token):
    raise ValueError(f'invalid asset JSON constant: {token}')


def _validate_json_text(value):
    if isinstance(value, str):
        # JSON escapes can decode to lone surrogates that cannot reach UTF-8 consumers.
        value.encode('utf-8')
    elif isinstance(value, dict):
        for key, child in value.items():
            key.encode('utf-8')
            _validate_json_text(child)
    elif isinstance(value, list):
        for child in value:
            _validate_json_text(child)


def _json(raw):
    value = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=_unique_keys,
                       parse_constant=_reject_json_constant)
    _validate_json_text(value)
    return value


def _validate_atlas_depth(value, depth=1):
    if isinstance(value, dict):
        children = value.values()
    elif isinstance(value, list):
        children = value
    else:
        return
    if depth > _ATLAS_JSON_MAX_DEPTH:
        raise ValueError('atlas index exceeds maximum JSON nesting depth')
    for child in children:
        _validate_atlas_depth(child, depth + 1)


def _member(root, name):
    path = PurePosixPath(name)
    if (path.as_posix() != name or path.is_absolute() or '..' in path.parts
            or not path.parts or ':' in name or '\\' in name):
        raise ValueError(f'invalid asset path: {name}')
    result = root.joinpath(*path.parts).resolve()
    if not result.is_relative_to(root.resolve()):
        raise ValueError(f'asset outside snapshot: {name}')
    return result


def _png_scanlines(width, height, bits_per_pixel, interlaced):
    offset = 0
    for x, y, step_x, step_y in (_PNG_ADAM7 if interlaced else ((0, 0, 1, 1),)):
        columns = (width - x + step_x - 1) // step_x
        rows = (height - y + step_y - 1) // step_y
        if columns > 0 and rows > 0:
            stride = 1 + (columns * bits_per_pixel + 7) // 8  # Filter byte and packed pixels.
            end = offset + stride * rows
            yield range(offset, end, stride)
            offset = end


def _validate_png_pixels(chunks, scanlines):
    expected = scanlines[-1].stop
    filters = (position for scan in scanlines for position in scan)
    filter_at = next(filters, expected)
    offset = 0
    stream = decompressobj()
    try:
        for chunk in chunks:
            if chunk and stream.eof:
                raise ValueError('unexpected atlas PNG image data after pixel stream')
            while chunk and not stream.eof:
                pixels = stream.decompress(chunk, min(65536, expected - offset + 1))
                end = offset + len(pixels)
                if end > expected:
                    raise ValueError('excess atlas PNG pixels')
                while filter_at < end:
                    if pixels[filter_at - offset] > 4:
                        raise ValueError('invalid atlas PNG scanline filter')
                    filter_at = next(filters, expected)
                offset = end
                chunk = stream.unconsumed_tail
    except ZlibError as error:
        raise ValueError('invalid atlas PNG pixel stream') from error
    if not stream.eof or offset != expected:
        raise ValueError('incomplete atlas PNG pixel stream')


def _png_size(raw):
    if raw[:16] != b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR' or len(raw) < 33:
        raise ValueError('invalid atlas PNG')
    width, height, depth, color, compression, filter_method, interlace = struct.unpack_from(
        '>IIBBBBB', raw, 16)
    channels, depths = _PNG_COLOR_TYPES.get(color, (0, ()))
    if (not 0 < width < 2**31 or not 0 < height < 2**31 or depth not in depths
            or compression != 0 or filter_method != 0 or interlace not in (0, 1)):
        raise ValueError('invalid atlas PNG header')
    data = memoryview(raw)
    offset, prior_kind, palette = 8, None, False
    chunks = []
    while offset + 12 <= len(data):
        length, kind = struct.unpack_from('>I4s', data, offset)
        end = offset + 8 + length
        if end + 4 > len(data) or crc32(data[offset + 4:end]) != struct.unpack_from('>I', data, end)[0]:
            break
        if kind == b'IEND':
            if length == 0 and chunks and end + 4 == len(data):
                scanlines = tuple(_png_scanlines(width, height, channels * depth, interlace))
                _validate_png_pixels(chunks, scanlines)
                return width, height
            break
        if kind == b'IDAT':
            if (chunks and prior_kind != b'IDAT') or (color == 3 and not palette):
                break
            chunks.append(data[offset + 8:end])
        elif kind == b'PLTE':
            max_entries = 1 << depth if color == 3 else 256
            if palette or chunks or color in (0, 4) or length % 3 or not 0 < length <= 3 * max_entries:
                break
            palette = True
        elif kind[0] & 32 == 0 and offset != 8:  # IHDR is the only other supported critical chunk.
            break
        prior_kind = kind
        offset = end + 4
    raise ValueError('incomplete or corrupt atlas PNG')


@dataclass(frozen=True)
class UnitDisplay:
    native_id: str | None
    name: str
    portrait_id: str | None
    version: str
    known: bool
    portrait_known: bool = False
    code: str = ''
    description: str = ''


@dataclass(frozen=True)
class StageDisplay:
    raw: str | None
    label: str
    code: str = ''
    name: str = ''
    zone: str = ''
    stage_id: str = ''
    stage_type: str = ''
    known: bool = False
    version: str = ''

    @property
    def detail(self):
        return f'原始关卡 ID：{self.raw or "—"} · {self.description}'

    @property
    def description(self):
        if self.raw is None:
            return '未知关卡'
        if not self.known:
            return f'代号 {self.label}'
        return f'代号 {self.code or "—"} · 名称 {self.name or "—"} · 区域 {self.zone or "—"}'


def _short_code(raw):
    parts = [part for part in _SUFFIX.split(raw) if part]
    value = parts[-1] if parts else raw
    return value.removeprefix('level_') or raw


def _stage_entries(payload):
    if payload['schema_version'] != 1:
        raise ValueError('unsupported stage catalog schema')
    stages = {}
    keys = {}
    for raw, fields in payload['stages'].items():
        if not raw or not isinstance(fields, list) or len(fields) != 5 or not all(
                isinstance(field, str) for field in fields):
            raise ValueError(f'invalid stage entry: {raw}')
        stages[raw] = tuple(fields)
        if fields[0]:
            keys[fields[0]] = stages[raw]
    for alias, raw in (payload.get('aliases') or {}).items():
        keys.setdefault(alias, stages[raw])
    return stages, keys


class GameAssets:
    def __init__(self, version='', *, units=None, portraits=None, stages=None, stage_ids=None, atlases=()):
        self.version = version
        self._units = units or {}
        self._portraits = portraits or {}
        self._stages = stages or {}
        self._stage_ids = stage_ids or {}
        self._atlases = tuple(atlases)

    @property
    def data_version(self):
        return self.version

    @property
    def stages(self):
        return dict(self._stages)

    def resolve_unit(self, native_id, saved_name=''):
        if not isinstance(native_id, str) or not native_id:
            return UnitDisplay(None, saved_name if isinstance(saved_name, str) else '',
                               None, self.version, False)
        name, code, description = self._units.get(native_id, ('', '', ''))
        return UnitDisplay(native_id, name or native_id, native_id, self.version, bool(name),
                           native_id in self._portraits, code, description)

    def portrait_location(self, native_id):
        """Return the manifest's atlas and cell index for an exact native ID."""
        return self._portraits.get(native_id)

    def unit_names(self):
        return {native_id: name for native_id, (name, _, _) in self._units.items() if name}

    def enemy_labels(self):
        return {key: dict(name=name, code=code, desc=desc)
                for key, (name, code, desc) in self._units.items()}

    def desktop_atlases(self):
        return dict(version=self.version, atlases=list(self._atlases))

    def resolve_stage(self, stage_id, saved_name=''):
        raw = stage_id if isinstance(stage_id, str) and stage_id.strip() else None
        if raw is None:
            saved = saved_name if isinstance(saved_name, str) else ''
            return StageDisplay(None, saved or '关卡未知', name=saved, version=self.version)
        key = raw.strip()
        entry = self._stages.get(key) or self._stage_ids.get(key)
        if entry is None:
            return StageDisplay(raw, _short_code(key), version=self.version)
        internal_id, stage_type, code, name, zone = entry
        if stage_type == 'MAIN':
            label = code or name
        elif stage_type == 'ROGUELIKE':
            label = name or code
        else:
            label = ' '.join(part for part in (code, name) if part)
        return StageDisplay(raw, label or _short_code(key), code, name, zone, internal_id,
                            stage_type, bool(code or name), self.version)

    # Legacy stage catalog consumers call resolve() on the returned object.
    resolve = resolve_stage


def read_snapshot(root, manifest):
    """Validate every declared file before making any part of a snapshot visible."""
    root = Path(root)
    raw = _member(root, manifest).read_bytes()
    header = _json(raw)
    if type(header['schema_version']) is not int or header['schema_version'] != 1:
        raise ValueError('unsupported game asset schema')
    json_files, png_sizes = {}, {}
    for name, expected in header['files'].items():
        content = _member(root, name).read_bytes()
        if sha256(content).hexdigest() != expected:
            raise ValueError(f'asset digest mismatch: {name}')
        if name.endswith('.png'):
            png_sizes[name] = _png_size(content)
        else:
            json_files[name] = _json(content)

    catalogs = header['unit_catalogs']
    if set(catalogs) - set(UNIT_TYPES):
        raise ValueError('unknown unit catalog category')
    units, categories = {}, {}
    for category in UNIT_TYPES:
        rows = json_files[catalogs[category]] if category in catalogs else {}
        if category == 'device' and category in catalogs:
            if rows['schema_version'] != 1:
                raise ValueError('unsupported device catalog schema')
            rows = rows['names']
        for native_id, row in rows.items():
            if isinstance(row, str):
                row = {'name': row}
            fields = tuple('' if row.get(key) is None else row[key] for key in ('name', 'code', 'desc'))
            if not _ID.fullmatch(native_id) or native_id in units or not all(
                    isinstance(field, str) for field in fields):
                raise ValueError(f'invalid or conflicting unit entry: {native_id}')
            units[native_id] = fields
            categories[native_id] = category
    for category, rows in header['unit_overrides'].items():
        if category not in UNIT_TYPES:
            raise ValueError(f'unknown unit category: {category}')
        for native_id, override in rows.items():
            name = override['name']
            if (not _ID.fullmatch(native_id) or categories.get(native_id, category) != category
                    or not isinstance(name, str) or not name):
                raise ValueError(f'invalid unit display override: {native_id}')
            units[native_id] = (name, *units.get(native_id, ('', '', ''))[1:])
            categories[native_id] = category

    portraits = {}
    atlases = header['atlases']
    for atlas in atlases:
        index = json_files[atlas['manifest']]
        _validate_atlas_depth(index)
        cell, columns = index['cell_size'], index['columns']
        size = png_sizes.get(atlas['normal'])
        if size is None or png_sizes.get(atlas['muted']) != size:
            raise ValueError('missing or mismatched atlas PNG pair')
        width, height = size
        if (type(cell) is not int or type(columns) is not int or cell <= 0 or columns <= 0
                or width != cell * columns or height < cell or height % cell):
            raise ValueError('invalid atlas dimensions')
        for native_id, entry in index['portraits'].items():
            position = entry['index']
            if (not _ID.fullmatch(native_id) or native_id in portraits or type(position) is not int
                    or not 0 <= position < (height // cell) * columns):
                raise ValueError(f'invalid or conflicting portrait: {native_id}')
            portraits[native_id] = (atlas['manifest'], position)
    stages, stage_ids = _stage_entries(json_files[header['stage_catalog']])
    return GameAssets(sha256(raw).hexdigest(), units=units, portraits=portraits, stages=stages,
                      stage_ids=stage_ids, atlases=atlases)


def load_snapshot(root=ROOT, manifests=MANIFESTS):
    for manifest in manifests:
        try:
            return read_snapshot(root, manifest)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
            continue
    return GameAssets()


def read_stage_catalog(catalog_path=None, manifest_path=None):
    """Compatibility for callers reading an explicit legacy stage catalog."""
    if catalog_path is None:
        return current()
    try:
        raw = Path(catalog_path).read_bytes()
        stages, stage_ids = _stage_entries(_json(raw))
        return GameAssets(sha256(raw).hexdigest(), stages=stages, stage_ids=stage_ids)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return GameAssets()


@cache
def current():
    # WPF holds read handles to its startup inputs across worker replacement.
    pinned = os.environ.get('ARKDPS_GAME_ASSET_MANIFESTS')
    manifests = MANIFESTS if pinned is None else tuple(
        name for name in pinned.split(';') if name in MANIFESTS)
    return load_snapshot(manifests=manifests)


def row_unit(owner, row):
    """Resolve an explicit native CID or a native-format historical owner."""
    explicit = row.get('cid')
    cid = None
    if isinstance(explicit, str) and _ID.fullmatch(explicit):
        uid = row.get('unique_id')
        player = row.get('player_uid')
        actor_owner = f'{explicit}#{uid}' if type(uid) is int and uid > 0 else None
        if owner == explicit or (actor_owner and owner in (actor_owner, f'{player}:{actor_owner}')):
            cid = explicit
    if cid is None and _NATIVE_OWNER.fullmatch(owner):
        cid = owner
    return current().resolve_unit(cid, row.get('name') or owner)


def row_display_fields(owner, row):
    unit = row_unit(owner, row)
    return dict(name=unit.name, portrait_id=unit.portrait_id)


def display_statistics(statistics):
    rows = statistics.get('rows') or {}
    return dict(statistics, rows={
        owner: dict(row, **row_display_fields(owner, row)) for owner, row in rows.items()
    })


def display_enemies(telemetry):
    snapshot = current()
    rows = []
    for row in telemetry.get('rows') or ():
        unit = snapshot.resolve_unit(row.get('eid'), row.get('name', ''))
        rows.append(dict(row, name=unit.name, code=unit.code or row.get('code', '')))
    return dict(telemetry, rows=rows)
