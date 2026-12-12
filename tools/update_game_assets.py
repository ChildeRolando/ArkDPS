"""Build a reader-verified game asset candidate from a locked JSON request."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from game_assets import _json
from game_assets_update import update_game_assets


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('request', type=Path, help='JSON file with target and locked inputs')
    parser.add_argument('candidate_dir', type=Path, help='New directory for the complete candidate')
    args = parser.parse_args()
    try:
        request = _json(args.request.read_bytes())
        for source in request['sources']:
            if source.get('local_path') is not None:
                source['local_path'] = args.request.parent / source['local_path']
        if request.get('previous_root') is not None:
            request['previous_root'] = args.request.parent / request['previous_root']
        result = update_game_assets(**request, candidate_dir=args.candidate_dir)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError) as error:
        parser.error(str(error))
    print(json.dumps(result, ensure_ascii=True, sort_keys=True, indent=2))
    return int(result['status'] == 'failed')


if __name__ == '__main__':
    raise SystemExit(main())
