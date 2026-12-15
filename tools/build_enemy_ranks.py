"""Generate a content-addressed enemy rank snapshot from a pinned CN handbook."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re


def snapshot(raw, expected_sha256):
    if sha256(raw).hexdigest() != expected_sha256:
        raise ValueError('enemy handbook source digest mismatch')
    records = json.loads(raw)['enemyData']
    if not isinstance(records, dict) or not records:
        raise ValueError('missing enemy handbook')
    ranks = {}
    for key, row in records.items():
        if (not re.fullmatch('enemy_[a-zA-Z0-9_]+', key) or not isinstance(row, dict)
                or row.get('enemyId') != key or row.get('enemyLevel') not in ('NORMAL', 'ELITE', 'BOSS')):
            raise ValueError(f'invalid enemy rank for {key}')
        ranks[key] = row['enemyLevel']
    document = dict(source_sha256=expected_sha256, ranks=ranks)
    return (json.dumps(document, indent=2, sort_keys=True) + '\n').encode('ascii')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('handbook', type=Path)
    parser.add_argument('--sha256', required=True)
    parser.add_argument('--output', type=Path, default=Path(__file__).resolve().parents[1]
                        / 'vendor/arknights-game-data/enemy-ranks')
    args = parser.parse_args()
    payload = snapshot(args.handbook.read_bytes(), args.sha256)
    path = args.output / (sha256(payload).hexdigest() + '.json')
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if path.read_bytes() != payload:
            raise ValueError(f'conflicting enemy rank snapshot at {path}')
    else:
        with path.open('xb') as stream:
            stream.write(payload)
    print(path.name)


if __name__ == '__main__':
    main()
