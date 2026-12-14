"""Entrypoint for the isolated CPython Windows distribution."""
import base64
import hashlib
import json
from pathlib import Path
import sys
import zlib


def envelope(payload, kind):
    snapshot = json.dumps(payload, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')
    compressed = zlib.compress(snapshot, 9)
    encoded = base64.b64encode(compressed).decode('ascii')
    if len(encoded) > (21000 if kind == 'SUMMARY' else 12000):
        raise RuntimeError('Result exceeds private transport budget')
    print(f'ARKDPS-{kind}-1', hashlib.sha256(compressed).hexdigest(), encoded)


def export_summary(path):
    from experience_service.analytics import summarize
    from experience_service.store import database
    if not path.is_file():
        raise FileNotFoundError('Missing private store')
    with database(path) as db:
        # The cloud operator receives a compressed aggregate, never the database.
        envelope(summarize(db), 'SUMMARY')


def export_cases(path, page, reference=''):
    # Admin-only, explicitly requested. The caller must encrypt the result on
    # the host before returning it. Never select any automatic report or ID.
    from datetime import timedelta
    import re
    from experience_service.store import database, RULES, today
    if not path.is_file() or not 1 <= page <= 100000 or not re.fullmatch('(?:[A-F0-9]{12})?', reference):
        raise ValueError('Invalid case selection')
    end = today()
    start = end - timedelta(days=RULES['feedback_days'] - 1)
    with database(path) as db:
        query = '''SELECT substr(hex(f.ticket),1,12), f.day, f.version, f.issue, f.platform, f.status, f.fps,
                          d.note, d.trace FROM feedback f LEFT JOIN feedback_details d ON d.ticket=f.ticket
                   WHERE f.day BETWEEN ? AND ? AND (?='' OR substr(hex(f.ticket),1,12)=?)
                   ORDER BY f.day DESC, f.ticket LIMIT 8 OFFSET ?'''
        rows = db.execute(query, (start.isoformat(), end.isoformat(), reference, reference, (page-1)*8))
        payload = [dict(reference=ref, day=day, version=version, issue=issue, platform=platform,
                        status=status, fps=fps, note=note or '', trace=json.loads(trace or '[]'))
                   for ref, day, version, issue, platform, status, fps, note, trace in rows]
    envelope(payload, 'CASES')

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    if sys.argv[1:2] == ['service'] and len(sys.argv) == 3:
        from experience_service.windows_service import main
        main(sys.argv[2])
    elif sys.argv[1:2] == ['summary'] and len(sys.argv) == 3:
        export_summary(Path(sys.argv[2]) / 'plan.sqlite')
    elif sys.argv[1:2] == ['cases'] and len(sys.argv) in (4, 5):
        export_cases(Path(sys.argv[2]) / 'plan.sqlite', int(sys.argv[3]), *sys.argv[4:])
    elif sys.argv[1:] == ['check']:
        from experience_service.analytics import summarize
        from experience_service.store import database
        from experience_service.windows_service import PORT
        with database(':memory:') as db:
            if summarize(db)['recent'] is not None or PORT != 9086:
                raise RuntimeError('Receiver self-check failed')
        print('ARKDPS-RECEIVER-OK')
    else:
        raise SystemExit('Use check, service, summary or cases')
