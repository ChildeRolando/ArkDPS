"""Offline proof for owned ARM64 runs and the corresponding two x64 providers.

No ADB, Frida or native build is required. Only the deterministic owned
scenario is in scope. These receipts do not establish gameplay performance.
"""
from argparse import ArgumentParser
from datetime import datetime
from hashlib import sha256
import gzip
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from atomic_hp import preflight_settlements
from event_probe import atomic_hp_settlement_capability, unique_message_fields

ROUTES = ('direct', 'buff20', 'shield')
ORDERS = (0, 1, 2, 0, 1, 2, 3, 0, 4)
CASES = ('full', 'loss', 'missing', 'full', 'product')
ROOTS = ('controller', 'native', 'logger', 'stats', 'level')
APK = '582b6376a84620b575d4c7efd63e9e1837bf59108ded948e2593bea9e5b5272d'
SERVER = 'f6fee988d080b1f83ec9fa01b94cbd1ca4bd70441f17cd6e29956bea75c792b9'


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def load(path):
    path = Path(path)
    raw = path.read_bytes()
    if path.suffix == '.gz':
        raw = gzip.decompress(raw)
    return json.loads(raw, object_pairs_hook=unique_message_fields)


def relative_events(events, *, mode, roots):
    """Preserve all payments, scope facts and identities after rebasing.

    PC warms up with extra calls. Android's OS allocates each independent
    heap. Verify each platform's explicit mode and five roots before stripping
    those differences. Leave all non-relative ledger fields untouched.
    """
    normalized = json.loads(encode(events))
    origin = int(roots[0], 16)
    after = normalized[0]['sequence'] - 1
    base = normalized[0]['proof']['atomic_hp_pending']['root_frame_id'] - 1
    for i, event in enumerate(normalized, 1):
        scope = event['native_autochess_scope']
        require(scope.pop('collection_mode') == mode and scope['phase'] == 4
                and scope['verified_same_frame'] is True
                and scope['scope_key'] == ':'.join(roots) + ':autochess:0', 'scope mismatch')
        scope['scope_key'] = [int(value, 16) - origin for value in roots]
        event['sequence'] -= after
        require(event['sequence'] == i, 'event gap')
        proof = event['proof']
        if event['kind'] == 'damage_settlement':
            event['target_instance'] = int(event['target_instance'], 16) - origin
            pending = proof['atomic_hp_pending']
            pending['frame_id'] -= base
            pending['root_frame_id'] -= base
        else:
            require(event['kind'] == 'atomic_hp_commit', 'unexpected owned event')
            ledger = proof['atomic_hp_commit']
            ledger['root_frame_id'] -= base
            for target in ledger['targets']:
                target['target_instance'] = int(target['target_instance'], 16) - origin
            for transfer in ledger['transfers']:
                transfer[0] -= base
            for row in ledger['frames'] + ledger['components'] + ledger.get('observations', []):
                row['frame_id'] -= base
                for layer in row.get('shield_layers') or ():
                    layer['layer_id'] = int(layer['layer_id'], 16) - origin
                for key in ('event_sequence', 'entry_sequence', 'exit_sequence'):
                    if row.get(key) is not None:
                        row[key] -= after
    return sha256(encode(normalized)).hexdigest()


def captured_bytes(point, edges):
    state = point['native_async_capture']
    require(not state['failure_code'] and not state['queue_failure'] and state['active'] == 0
            and state['queue_epoch'] == 1, 'capture failure')
    for field in ('reserved_ticket', 'processed_ticket', 'published_ticket', 'closed_ticket'):
        require(state[field] == edges, 'different ticket at ' + field)
    lane, = state['lane_metrics']
    require(lane['captured_records'] == lane['consumed_records'] == edges
            and lane['counter_snapshot_consistent'] is True and lane['capture_uncertain_records'] == 0
            and lane['captured_bytes'] == lane['consumed_bytes'], 'incomplete lane')
    return state['replayed_snapshot_bytes'], lane['captured_bytes']


def full_trial(run, row):
    ready = row['ready']
    require(row['step'] == 'ready' and not row['error'] and not row['script_errors']
            and row['remembered'] is True and row['acknowledged'] is True
            and encode(row['callback_code_retired']) == b'[false,false]', 'lost owned observer')
    require(ready == row['hello'] and ready['ready'] is True and ready['native_process_pid'] == run['pid'] and ready['arch'] == 'arm64'
            and ready['fixture'] == 'owned-android-c8' and ready['interceptor'] == 'frida'
            and ready['owned_plans'] == 12 and ready['owned_edges'] == [14, 54, 20, 14, 2]
            and 0 < ready['owned_heap_bytes'] <= ready['owned_mapped_bytes'] <= 64 << 20
            and ready['effective_event_queue_memory_mib'] == 512, 'wrong ARM64 fixture')
    require(all(type(ready[key]) is int and ready[key] == 1 for key in (
            'native_android_worker_version', 'native_mark_scheduler_version', 'native_sampling_version',
            'mode_control_version', 'capture_pause_version', 'native_capture_pause_version',
            'event_queue_memory_version', 'terminal_read_version', 'queue_epoch')), 'wrong capabilities')
    calls = row['calls']
    require(tuple(call['route'] for call in calls) == ORDERS
            and all(ready['owned_edges'][call['route']] == call['edges']
                    and int(call['thread_cpu_ns']) > 0 for call in calls)
            and row['paused_call']['edges'] == 14, 'callback topology')
    wire = []
    for message in row['wire']:
        result = message['result']
        if result.get('retry'):
            require(message['op'] == 'mark' and not result.get('events')
                    and not result.get('error') and not result.get('acknowledged')
                    and result.get('mark_retry_reason') == 'native_fresh_publication_not_ready',
                    'invalid sampling retry')
            continue
        if 'native_request_error' not in result:
            require(result['queue_epoch'] == 1 and not result.get('error'), 'wrong epoch or failure')
        if message['op'] in ('mark', 'read', 'terminal_read'):
            require(atomic_hp_settlement_capability(result) == result['partial_damage_version'] == 8,
                    'non-C8 read')
        wire.append(message)
    require([m['op'] for m in wire] == ['capture_control'] * 2 + ['mark', 'read', 'ack'] * 3
            + ['mark', 'mark', 'ack', 'read', 'read', 'mark', 'terminal_read', 'mark', 'ack'],
            'delivery order')
    results = [m['result'] for m in wire]
    for revision, result in enumerate(results[:2], 1):
        require(result['native_quiet'] is True and result['paused'] is (revision == 1)
                and result['applied_revision'] == revision and result['sequence'] == 1, 'pause leaked data')
    guard = row['guard']
    roots = guard['roots']
    require(row['anchor_guard'] == guard and guard['frame'] == guard['end'] == 30
            and int(guard['fixed']) == 1 << 32 and guard['state'] == 2, 'independent clock')
    lower = ready['owned_heap_base']
    require(len(roots) == len(set(roots)) == 5
            and all(lower <= int(p, 16) < lower + ready['owned_heap_bytes'] for p in roots),
            'foreign root')
    for i in (2, 5, 8, 11, 12):
        result = results[i]
        require(result['native_stage_id'] == guard['stage'] and result['native_process_pid'] == run['pid']
                and result['native_frame'] == guard['frame'] and result['native_fixed_time'] == guard['fixed']
                and result['native_identity'] == dict(zip(ROOTS, roots))
                and result['native_generation'] == 1, 'wrong mark or generation')
    require(wire[12]['arguments']['sampling'] == 'confirm' and wire[12]['arguments']['with_presence'] is True
            and wire[12]['arguments']['publication_token'] == results[11]['native_publication']['token']
            and results[11]['sequence'] == results[12]['sequence'] == 16, 'wrong closing transaction')
    point = results[12]['native_autochess_presence']
    require(point['status'] == 'available' and point['units'] == [] and point['collection_mode'] == 'local'
            and point['frame'] == guard['frame'] and point['native_fixed_time'] == guard['fixed']
            and point['scope_key'] == ':'.join(roots) + ':autochess:0'
            and all('native_autochess_presence' not in r for i, r in enumerate(results) if i != 12),
            'unbound optional sample')
    require(results[13] == {'native_request_error': {'code': 'request_rejected'}}
            and wire[13]['arguments'] == {'sequence': 16}, 'early ACK not rejected')
    require([results[i]['acknowledged'] for i in (4, 7, 10, 19)] == [3, 5, 7, 16], 'ACK changed')
    totals = [0, 0]
    metrics = {}
    events = []
    for i, (label, offset, edges) in enumerate(zip(ROUTES, (2, 5, 8), (14, 68, 88))):
        now = captured_bytes(results[offset], edges)
        metrics[label] = dict(edges=calls[i]['edges'], snapshot_bytes=now[0] - totals[0],
                              queue_bytes=now[1] - totals[1], thread_cpu_ns=int(calls[i]['thread_cpu_ns']))
        totals = now
    for offset, after, through, mark in ((3, 0, 3, 2), (6, 3, 5, 5), (9, 5, 7, 8),
                                         (14, 7, 16, 12), (15, 7, 16, 12), (17, 7, 16, 16)):
        result = results[offset]
        require(result['after'] == after and result['through'] == through
                and [e['sequence'] for e in result['events']] == list(range(after+1, through+1))
                and result['native_publication'] == results[mark]['native_publication']
                and result['native_publication']['sequence'] == through
                and wire[offset]['arguments']['after'] == after and wire[offset]['arguments']['through'] == through
                and wire[offset]['arguments']['publication_token'] == result['native_publication']['token'],
                'read without matching publication')
        if offset <= 14:
            events.extend(result['events'])
    tail = results[14]['events']
    require(encode(tail) == encode(results[15]['events']) == encode(results[17]['events']),
            'ordinary and terminal replay differ')
    require(results[16]['terminal_boundary'] == results[17]['terminal_boundary'] == results[18]['terminal_boundary']
            and results[16]['native_publication']['terminal_verified'] is True
            and results[17]['terminal_only'] is True and row['terminal']['sequence'] == 16
            and row['terminal']['native_identity'] == dict(zip(ROOTS, roots))
            and row['terminal']['native_battle_state'] == 3, 'wrong destroy boundary')
    session = (*run['process_instance'], run['pid'], *(int(roots[i], 16) for i in (0, 3, 4)))
    require(row['terminal']['native_session'] == ':'.join(map(str, session))
            and row['terminal']['source_build'] == 'android:2.7.91', 'terminal process changed')
    require(row['stop']['native_quiet'] is True and row['stop']['active'] == 0
            and row['stop']['queue_epoch'] == 1 and not row['stop']['error'],
            'stop unconfirmed')
    require(events[0]['kind'] == 'enemy_enter', 'wrong origin')
    batch = preflight_settlements(events, 8, 8)
    require(batch.hp == {2: 40, 4: 40, 6: 30, 8: 40, 10: 40, 12: 30, 15: 40}
            and set(batch.gaps) == {14} and batch.gaps[14].hp and batch.resources[14].hp_reconciled
            and not batch.resources[14].sources, 'misattributed HP')
    require(set(batch.components) == set(batch.hp)
            and all(item.nominal == 40 and item.shield == (10 if seq in (6, 12) else 0)
                    and item.mitigation == (80, 40) for seq, item in batch.components.items()), 'wrong component')
    unowned = events[13]['proof']['atomic_hp_commit']
    require(unowned['targets'][0]['unattributed_hp_debit'] == 40
            and unowned['observations'][0]['source_status'] == 'conflict', 'missing conflict')
    return dict(metrics=metrics, raw_edges=206, final_bytes=captured_bytes(results[17], 206),
                acknowledged=16, hits=len(batch.hp), paid=sum(batch.hp.values()),
                unassigned=40, shield=sum(v.shield for v in batch.components.values()),
                tail_sha256=relative_events(tail, mode='local', roots=roots))


def verify_run(run):
    require(run['released'] is True and not run['cleanup_errors'] and not run['error']
            and run['verified_stages'] == 5 and run['removed_stages'] == 0
            and run['shell_uid'] == '2000' and (run['android'] == '12.0' or run.get('restored_shell_uid') == '2000')
            and run['build']['ark-owned-armprobe.apk'] == APK and run['server_sha256'] == SERVER,
            'fixture or cleanup mismatch')
    times = [datetime.fromisoformat(run['steps'][field]) for field in (
        'launch', 'booted', 'app_ready', 'collect', 'release_begin', 'release_end')]
    require(all(a < b for a, b in zip(times, times[1:])), 'lease order')
    require(run['guest']['ro.product.cpu.abi'] == 'x86_64' and run['guest']['ro.dalvik.vm.native.bridge'] == 'libnb.so'
            and (run['android'], run['guest']['ro.build.version.sdk']) in (('12.0', '32'), ('12.0', '31'), ('15.0', '35')),
            'wrong translated system')
    trials = run['trials']
    require(tuple(row['case'] for row in trials) == tuple(run['planned_cases']) == CASES
            and all(row['released'] is True and row['app_alive'] is True for row in trials),
            'incomplete reattachment sequence')
    first, loss, missing, second, product = trials
    require(first['sha256'] == loss['sha256'] == second['sha256'] and len({
            first['sha256'], missing['sha256'], run['product_sha256']}) == 3, 'worker identities')
    require(all(not trial.get('acknowledged') and not trial.get('unexpected_mark')
                for trial in (loss, missing, product)), 'failure was acknowledged')
    require(loss['script_lost'] is True and not loss['wire'] and not loss['error']
            and not missing['wire'] and 'native capture failed' in missing['error']
            and not product['wire'] and 'native worker initialization failed' in product['error'],
            'failed input published a prefix')
    return [full_trial(run, row) for row in (first, second)]


def compare(android12, android15, pc):
    require(android12['android'] == '12.0' and android15['android'] == '15.0'
            and all(android12[k] == android15[k] for k in ('commit', 'product_sha256', 'collector_sha256'))
            and android12['trials'][0]['sha256'] == android15['trials'][0]['sha256'], 'different builds')
    trials = verify_run(android12) + verify_run(android15)
    require(pc['owned_only'] is True and pc['final']['arkpie'] == pc['final']['frida'], 'different PC deliveries')
    require('native capture failed: code=5' in pc['lost_listener']
            and all('native capture failed: code=6' in pc['missing_evidence'][k] for k in ('frida', 'arkpie')),
            'missing PC negative controls')
    pc_tail = pc['final']['frida']
    require(all(pc_tail[k] is True for k in ('rejected_early_ack', 'rejected_false_resume',
                                              'quiet_stop', 'repeated_stop'))
            and pc_tail['ack'] == pc_tail['terminal']['sequence'] == pc_tail['events'][-1]['sequence'],
            'PC transaction incomplete')
    preflight_settlements(pc_tail['events'], 8, 8, baseline_sequence=pc_tail['events'][0]['sequence'] - 1)
    pc_roots = [pc_tail['terminal'][key] for key in ROOTS]
    expected = relative_events(pc_tail['events'], mode='all', roots=pc_roots)
    require(all(row['tail_sha256'] == expected for row in trials), 'different C8 commits')
    result = dict(trials[0])
    result.pop('metrics')
    result['per_route'] = {}
    for label in ROUTES:
        rows = [r['metrics'][label] for r in trials]
        common = {key: rows[0][key] for key in ('edges', 'snapshot_bytes', 'queue_bytes')}
        for item in rows + list(pc['summary'][label].values()):
            require(all(item[field] == value for field, value in common.items()), 'different capture work')
        result['per_route'][label] = dict(common, android_thread_cpu_ns=[r['thread_cpu_ns'] for r in rows],
            pc_cycles={name: pc['summary'][label][name]['cycles'] for name in ('frida', 'arkpie')})
    return dict(owned_only=True, runs=4, commit=android15['commit'], arm64_sha256=android15['product_sha256'],
                pc_sha256=pc['binary_sha256'], releases=[a['lease_seconds'] for a in (android12, android15)], **result)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('android12', 'android15', 'pc'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(load(args.android12), load(args.android15), load(args.pc)), indent=2))
