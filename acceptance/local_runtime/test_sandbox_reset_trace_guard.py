"""Exercise the saved-collector lifecycle with no native processes, COM, ETW or WSB."""

import json
from pathlib import Path, PureWindowsPath
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

import sandbox_reset_trace_guard as trace
import sandbox_fixture_host as wsb


class NativeDcsSnapshotTests(unittest.TestCase):
    def setUp(self):
        fixtures = Path(__file__).with_name('fixtures')
        self.spec = json.loads((fixtures / 'pla-native-646e491-probe-role.json').read_bytes())
        # The Windows Query XML omits only the machine-specific Security value here.
        self.snapshot = (fixtures / 'pla-native-646e491-inspect.xml').read_bytes()

    def test_native_query_snapshot_matches_sealed_probe(self):
        expected = ET.fromstring(trace.dcs_xml(self.spec))
        self.assertEqual(expected.findtext('TraceDataCollector/FileName'), 'reset')
        self.assertEqual(PureWindowsPath(self.spec['etl']).name, 'reset.etl')
        self.assertTrue(trace.matches_dcs(self.snapshot, self.spec))

    def test_native_query_snapshot_rejects_changed_sealed_fields(self):
        cases = (
            ('Duration', '99', 'Duration'),
            ('RootPath', r'C:\foreign', 'RootPath'),
            ('TraceDataCollector/FileName', 'other', 'TraceDataCollector/FileName'),
            ('TraceDataCollector/FileName', 'reset.etl', 'TraceDataCollector/FileName'),
            ('TraceDataCollector/StreamMode', '2', 'TraceDataCollector/StreamMode'),
            ('TraceDataCollector/LogCircular', '0', 'TraceDataCollector/LogCircular'),
            ('SegmentMaxSize', '17', 'SegmentMaxSize'),
            ('TraceDataCollector/TraceDataProvider/Guid', '{00000000-0000-0000-0000-000000000000}',
             'TraceDataCollector/TraceDataProvider'),
        )
        for path, replacement, mismatch in cases:
            with self.subTest(path=path, replacement=replacement):
                snapshot = ET.fromstring(self.snapshot)
                field = snapshot.find(path)
                self.assertNotEqual(field.text, replacement)
                field.text = replacement
                changed = ET.tostring(snapshot)
                self.assertEqual(trace.dcs_mismatch(changed, self.spec), f'DataCollectorSet/{mismatch}')
                self.assertFalse(trace.matches_dcs(changed, self.spec))


class TraceGuardTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.host = Path(directory.name) / 'host'
        self.root = self.host / 'guest-reset-pla'
        self.specs = {}
        for role, duration in trace.DURATIONS.items():
            folder = self.root / role
            folder.mkdir(parents=True)
            self.specs[role] = {'name': f'ARK40-test-{role}', 'marker': f'marker-{role}', 'root': str(folder),
                                'etl': str(folder / 'reset.etl'), 'duration': duration}
        self.collector = trace.Collector(self.specs['probe'])
        self.saved = {'state': 'absent'}
        self.live = {'code': 4201}
        self.now = 100.0
        self.operations = []
        self.errors = {}

        def native_call(operation):
            self.operations.append(operation)
            result = {'exit': 0, 'error': None, 'stderr': '', 'begin': trace.stamp(), 'end': trace.stamp()}
            if operation == 'create':
                self.saved = {'state': 'owned', 'status': 0, 'xml': trace.dcs_xml(self.collector.spec).decode()}
            if operation == 'start':
                self.saved['status'] = 1
                self.live = {'code': 0, 'etl': self.collector.spec['etl'], 'mode': 2, 'max_mb': 16}
            if operation == 'stop' and operation not in self.errors:
                self.expire()
            if operation == 'delete' and operation not in self.errors:
                self.saved = {'state': 'absent'}
            if operation == 'inspect':
                result['stdout'] = json.dumps(self.saved)
            result.update(self.errors.get(operation, {}))
            return result

        for parent, method, value in (
            (self.collector, 'call', native_call), (trace, 'query_trace', lambda _: self.live),
            (trace.time, 'monotonic', lambda: self.now), (trace.time, 'sleep', self.sleep),
            (trace, 'own_file', lambda path: path.stat()),
        ):
            patched = patch.object(parent, method, side_effect=value)
            patched.start()
            self.addCleanup(patched.stop)

    def sleep(self, seconds):
        self.now += seconds
        if getattr(self, 'expires_at', float('inf')) <= self.now:
            self.expire()

    def expire(self):
        self.saved['status'] = 0
        self.live = {'code': 4201}

    def run_probe(self, fault=None):
        def controller(*args, **kwargs):
            self.assertIn('probe-controller', args[0])
            self.collector.start()
            if fault is not None:
                raise fault
            self.now += 1
            return SimpleNamespace(returncode=0)

        with patch.object(trace.subprocess, 'run', side_effect=controller), \
                patch.object(self.collector, 'etl', return_value={'bytes': 64, 'sha256': 'mock'}):
            code = trace.probe(self.collector, [])
        return code, self.collector.read('probe-receipt')

    def test_preexisting_saved_name_never_mutated(self):
        self.saved = {'state': 'foreign'}
        with self.assertRaisesRegex(RuntimeError, 'still present'):
            self.collector.start()
        with self.assertRaisesRegex(RuntimeError, 'No owned create intent'):
            self.collector.clean()
        self.assertEqual(self.operations, ['inspect', 'inspect'])

    def test_preexisting_live_name_never_mutated(self):
        self.live = {'code': 0, 'etl': self.collector.spec['etl'], 'mode': 2, 'max_mb': 16}
        with self.assertRaisesRegex(RuntimeError, 'still present'):
            self.collector.start()
        with self.assertRaisesRegex(RuntimeError, 'No owned create intent'):
            self.collector.clean()
        self.assertEqual(self.operations, ['inspect', 'inspect'])

    def test_create_collision_never_mutates_existing_even_on_matching_readback(self):
        self.errors['create'] = {'exit': 1, 'stderr': 'create: HRESULT=0x803000B7'}
        with self.assertRaisesRegex(RuntimeError, '803000B7'):
            self.collector.start()
        with self.assertRaisesRegex(RuntimeError, 'ownership is unresolved'):
            self.collector.clean()
        self.assertNotIn('stop', self.operations)
        self.assertNotIn('delete', self.operations)

    def test_partial_create_rolls_back_only_owned_dcs_without_claiming_certainty(self):
        self.errors['create'] = {'exit': None, 'error': 'timeout'}
        with self.assertRaisesRegex(RuntimeError, 'create failed: timeout'):
            self.collector.start()
        self.assertEqual(self.collector.clean(), 'mutation_uncertain')
        self.assertEqual(self.saved, {'state': 'absent'})
        self.assertNotIn('start', self.operations)
        self.assertNotIn('stop', self.operations)

    def test_partial_start_stops_exact_owned_set_but_refuses_success(self):
        self.errors['start'] = {'exit': None, 'error': 'timeout'}
        with self.assertRaisesRegex(RuntimeError, 'start failed: timeout'):
            self.collector.start()
        self.assertEqual(self.collector.clean(), 'mutation_uncertain')
        self.assertLess(self.operations.index('stop'), self.operations.index('delete'))

    def test_saved_duration_drift_blocks_start(self):
        def changed_config():
            if 'create' not in self.operations:
                return {'state': 'absent'}
            return {**self.saved, 'xml': self.saved['xml'].replace('<Duration>12</Duration>', '<Duration>0</Duration>')}

        with patch.object(self.collector, 'dcs', side_effect=changed_config):
            with self.assertRaisesRegex(RuntimeError, 'DataCollectorSet/Duration'):
                self.collector.start()
        self.assertEqual(self.collector.clean(), 'absent_confirmed')
        self.assertNotIn('start', self.operations)

    def test_etw_name_reused_for_other_path_blocks_stop_and_delete(self):
        self.collector.start()
        self.live['etl'] = r'C:\unrelated.etl'
        receipt = {'first_error': 'preserve first error'}
        trace.finish(self.collector, receipt, natural=False)
        self.assertEqual(receipt['cleanup'], 'unconfirmed')
        self.assertEqual(receipt['first_error'], 'preserve first error')
        self.assertNotIn('stop', self.operations)
        self.assertNotIn('delete', self.operations)

    def test_stop_timeout_or_query_denial_keeps_saved_dcs(self):
        self.collector.start()
        self.errors['stop'] = {'exit': None, 'error': 'timeout'}
        with self.assertRaisesRegex(RuntimeError, 'stop failed: timeout'):
            self.collector.clean()
        self.live = {'code': 5}
        with self.assertRaisesRegex(RuntimeError, 'Exact ETW query failed: 5'):
            self.collector.clean()
        self.assertNotIn('delete', self.operations)

    def test_stale_dcs_delete_failure_never_certified(self):
        self.collector.start()
        self.expire()
        self.errors['delete'] = {'exit': 1, 'stderr': 'Access denied'}
        with self.assertRaisesRegex(RuntimeError, 'Access denied'):
            self.collector.clean(natural=True)
        self.assertEqual(self.saved['state'], 'owned')
        self.errors.clear()
        self.assertEqual(self.collector.clean(), 'absent_confirmed')

    def test_probe_controller_exits_then_native_expiry_and_deletion_pass(self):
        self.expires_at = 112
        code, receipt = self.run_probe()
        self.assertEqual(code, 0)
        self.assertLess(receipt['controller_exit']['monotonic'], receipt['absent_observed']['monotonic'])
        self.assertEqual(receipt['status'], 'passed')
        self.assertIn('delete', self.operations)
        self.assertNotIn('stop', self.operations)

    def test_probe_missing_native_expiry_rolls_back_and_blocks_capture(self):
        code, receipt = self.run_probe()
        self.assertEqual(code, 1)
        self.assertIn('still active after native duration', receipt['first_error'])
        self.assertEqual(receipt['cleanup'], 'absent_confirmed')
        self.assertIn('stop', self.operations)
        with self.assertRaisesRegex(RuntimeError, 'not proven'):
            trace.capture(trace.Collector(self.specs['capture']), self.collector)
        self.assertEqual(self.operations.count('start'), 1)

    def test_probe_timeout_preserves_first_error_and_blocks_wsb_admission(self):
        code, receipt = self.run_probe(subprocess.TimeoutExpired('mock controller', 24))
        self.assertEqual(code, 1)
        self.assertIn('timed out', receipt['first_error'])
        self.assertIn('stop', self.operations)
        with self.assertRaisesRegex(RuntimeError, 'not proven'):
            trace.admit(trace.Collector(self.specs['capture']), self.collector)

    def test_crashed_owner_leaves_active_trace_to_native_expiry_and_stale_dcs_to_recovery(self):
        self.collector.start()
        # Model Python disappearing without stop/delete. Native expiration leaves only the DCS.
        self.expire()
        self.assertEqual(self.saved['state'], 'owned')
        self.assertEqual(self.collector.clean(), 'absent_confirmed')
        self.assertNotIn('stop', self.operations)

    def test_capture_admission_fails_on_stale_sample_and_cancel(self):
        capture = trace.Collector(self.specs['capture'])
        self.collector.mark('probe-receipt', {'status': 'passed', 'cleanup': 'absent_confirmed'})
        capture.mark('trace-ready', {'admit_before_monotonic': 115})
        capture.mark('live', {'time': trace.stamp()})
        trace.admit(capture, self.collector)
        self.now += trace.LIVE_SAMPLE_SECONDS + 1
        with self.assertRaisesRegex(RuntimeError, 'No fresh live'):
            trace.admit(capture, self.collector)
        (capture.folder.parent / 'cancel.request').touch()
        with self.assertRaisesRegex(RuntimeError, 'Cancellation'):
            trace.admit(capture, self.collector)

    def test_wsb_start_gate_runs_after_empty_list_and_before_intent_or_start(self):
        cli = SimpleNamespace(list=lambda: [], call=lambda _: self.fail('WSB start invoked'))
        def refuse():
            raise RuntimeError('capture closed during WSB inventory')

        with patch.object(wsb, 'Cli', return_value=cli):
            with self.assertRaisesRegex(RuntimeError, 'closed during WSB inventory'):
                wsb.execute({'run_id': 'test', 'kind': 'unmapped-start'}, self.host.parent, before_start=refuse)
        self.assertFalse((self.host / 'start-intent.json').exists())

    def test_native_scope_from_frozen_plan(self):
        sandbox = {'kind': 'unmapped-start', 'arguments': {name: [] for name in ('list', 'start', 'stop')}}
        with patch.object(trace, 'load_plan', return_value=(sandbox, self.host)):
            plan, _ = trace.make_plan('test', 'a' * 64)
        self.assertEqual(plan['providers'], [list(provider) for provider in trace.PROVIDERS])
        self.assertNotEqual(plan['roles']['probe']['name'], plan['roles']['capture']['name'])
        for spec in plan['roles'].values():
            xml = trace.dcs_xml(spec)
            self.assertTrue(trace.matches_dcs(xml, spec))
            changed = xml.replace(b'<SchedulesEnabled>0', b'<SchedulesEnabled>1')
            self.assertFalse(trace.matches_dcs(changed, spec))
            for command in spec['arguments'].values():
                self.assertNotIn('-ets', command)


if __name__ == '__main__':
    unittest.main()
