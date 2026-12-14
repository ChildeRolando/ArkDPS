"""Deterministic synthetic example, never reads the local collector or a live store."""
from datetime import timedelta
import hashlib
import json
import random

from .store import FEEDBACK, ingest, REPORTS, RULES


def populate(db, end):
    rng = random.Random(61)

    def identifier(value):
        return hashlib.sha256(str(value).encode('ascii')).hexdigest()[:32]

    for age in reversed(range(100)):
        day = end - timedelta(days=age)
        for i in range(168):
            initial = 99 if i < 68 else 60 if i < 110 else 22 if i < 140 else 12 if i < 152 else 3
            if age > initial or (age != initial and rng.random() > .48):
                continue
            pc = i % 4 != 0
            current = age < 19 - i % 10 and i >= 18
            success = rng.random() < (.95 if current else .85)
            games = rng.randint(1, 5) if success else 0
            gap = int(games > 0 and rng.random() < (.26 if current else .04))
            checks = rng.random() < .94
            staged = int(checks and rng.random() < .18)
            fall = int(staged and rng.random() < .16)
            stale = int(success and rng.random() < (.08 if current else .16))
            low = rng.randint(4, 10) if current else rng.randint(12, 26)
            source = 'pc_fps_' if pc else 'mumu_fps_'
            labels = dict(platform='native_pc' if pc else 'mumu', backend='native' if pc else 'mumu',
                          game='2.8.01', launch='selected', theme=('people', 'babel', 'lone-trail')[i % 3],
                          first_result='connected' if success else 'failed',
                          memory='16-31' if i % 3 else '32+', cores='9-16' if i % 4 else '5-8',
                          units='chinese' if i % 3 else 'western')
            if success:
                labels['connect_time'] = 'under_5s' if i % 3 else '5_to_29s'
            counts = dict(worker_started=1, worker_stopped=1, connection_attempt=1,
                          connected=int(success), connection_failed=int(not success),
                          sample_seen=int(success),
                          history_saved=games, history_reviewed=games, event_finished=games,
                          coverage_incomplete=gap, coverage_complete=games - gap, check_ok=int(checks),
                          stale=stale, recovered=int(stale and rng.random() < .9), check_failed=int(not checks),
                          update_found=staged, stage_delta=staged - fall, stage_fallback=fall,
                          layout_seen=1, hud_configured=int(i % 2 == 0), side_enabled=int(i % 3 == 0),
                          multiplayer_enabled=int(i % 8 == 1))
            if counts['recovered']:
                counts['recovered_10s'] = int((i + age) % 5 != 0)
            if games:
                counts.update({source + 'low': low, source + 'mid': 50, source + 'high': 300 - low,
                               source + 'unknown': (i + age) % 4,
                               'shield_unknown': int((i + age) % 29 == 0),
                               'mapping_conflict': int((i + age) % 83 == 0)})
            outcome = 'partial' if (i + age) % 67 == 0 else 'complete'
            if age != initial and (i + age) % 79 == 0:
                outcome, labels, counts = 'unconfirmed', {'launch': 'selected'}, {'worker_unconfirmed': 1}
            report = dict(report_id=identifier((i, age)), day=day.isoformat(),
                          version='1.0.0-rc.61' if current else '1.0.0-rc.60',
                          entry='new' if initial == age else 'returning', outcome=outcome,
                          groups=list(RULES['groups']), labels=labels,
                          counts={k: v for k, v in counts.items() if v})
            payload = dict(schema=RULES['schema'], experience_id=identifier(i), reports=[report])
            ingest(db, REPORTS, json.dumps(payload).encode(), now=day)
    for i in range(90):
        feedback = dict(schema=RULES['schema'], ticket=identifier(('feedback', i)),
                        day=(end - timedelta(days=i % 7)).isoformat(), version='1.0.0-rc.61',
                        issue=('lag', 'numbers', 'disconnect', 'stalled', 'lag', 'history')[i % 6],
                        platform='native_pc' if i % 4 else 'mumu',
                        status='stale' if i % 5 == 0 else 'playing', fps='low' if i % 7 < 3 else 'high')
        ingest(db, FEEDBACK, json.dumps(feedback).encode(), now=end)
