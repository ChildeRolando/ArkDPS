"""Resolve the native target ID against the bundled enemy handbook."""

from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import re

CATALOG_PATH = (Path(__file__).resolve().parent /
                'vendor/ark-source/game_data/catalogs/enemy_handbook.json')
RANKS_DIR = Path(__file__).resolve().parent / 'vendor/arknights-game-data/enemy-ranks'
CURRENT_RANKS = '02ff54cf418131103ea1ec2b195d5ddc32d37c2be109c5bd97c12ee9cec6342b'


def valid_rank_catalog(value):
    return isinstance(value, str) and (value == 'unavailable' or bool(re.fullmatch('[0-9a-f]{64}', value)))


@lru_cache(maxsize=4)
def _snapshot(directory: Path, digest: str):
    """Historical captures choose immutable bytes. Never look up a newer version."""
    if digest == 'unavailable' or not valid_rank_catalog(digest):
        return {}
    try:
        raw = (directory / (digest + '.json')).read_bytes()
        if sha256(raw).hexdigest() != digest:
            return {}
        payload = json.loads(raw)
    except (OSError, ValueError):
        return {}
    ranks = payload.get('ranks') if isinstance(payload, dict) else None
    if not isinstance(ranks, dict) or any(value not in ('NORMAL', 'ELITE', 'BOSS') for value in ranks.values()):
        return {}
    return {key: value == 'BOSS' for key, value in ranks.items()}


def capture_rank_catalog():
    # Record even an unavailable catalog so a future install cannot silently
    # classify the same capture using a different handbook.
    return CURRENT_RANKS if _snapshot(RANKS_DIR, CURRENT_RANKS) else 'unavailable'


@lru_cache(maxsize=1)
def _levels(path: Path) -> dict[str, bool]:
    try:
        payload = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    entries = payload.get('enemyData') if isinstance(payload, dict) else None
    if not isinstance(entries, dict):
        return {}
    levels = {}
    for target, entry in entries.items():
        if not isinstance(entry, dict) or entry.get('enemyId') != target:
            continue
        rank = entry.get('enemyLevel')
        if rank in ('NORMAL', 'ELITE', 'BOSS'):
            levels[target] = rank == 'BOSS'
    return levels


def classify_boss(target: str | None, *, catalog=None) -> bool | None:
    """Return the handbook's boss classification, or None for unknown IDs."""
    if not isinstance(target, str):
        return None
    if target.startswith(('char_', 'token_', 'trap_')):
        return False
    if target.startswith('enemy_'):
        if catalog is not None:
            if not isinstance(catalog, str):
                return None
            return _snapshot(RANKS_DIR, catalog).get(target)
        return _levels(CATALOG_PATH).get(target)
    return None
