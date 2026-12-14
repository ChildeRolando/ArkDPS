"""Local commands for the collector-independent experience service."""
import argparse
import json
from pathlib import Path

from .analytics import summarize
from .receiver import serve
from .store import database, expire, today


def export(data, target, *, demo=False):
    target = Path(target)
    if target.suffix.lower() != '.html':
        raise ValueError('The dashboard must be a separate .html file')
    template = Path(__file__).with_name('dashboard.html').read_text(encoding='utf-8')
    payload = json.dumps(dict(data, demo=demo), ensure_ascii=True, separators=(',', ':'), allow_nan=False)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(template.replace('/*EXPERIENCE_DATA*/null', payload.replace('<', r'\u003c')), encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description='Private ArkDPS experience reports')
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ('serve', 'dashboard', 'demo', 'prune'):
        cmd = sub.add_parser(name)
        if name != 'demo':
            cmd.add_argument('--db', type=Path, required=True)
        if name in ('demo', 'dashboard'):
            cmd.add_argument('--output', type=Path, required=True)
        if name == 'serve':
            cmd.add_argument('--port', type=int, default=9086)
    args = parser.parse_args()
    if args.command == 'serve':
        args.db.parent.mkdir(parents=True, exist_ok=True)
        serve(args.db, args.port)
    elif args.command == 'demo':
        from .synthetic import populate
        with database(':memory:') as db:
            populate(db, today())
            export(summarize(db), args.output, demo=True)
    else:
        if not args.db.is_file():
            parser.error('Database does not exist')
        with database(args.db) as db:
            if args.command == 'prune':
                with db:
                    expire(db, today())
            else:
                if args.output.resolve() == args.db.resolve():
                    parser.error('Choose a separate output path')
                export(summarize(db), args.output)


if __name__ == '__main__':
    main()
