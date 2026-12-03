"""Mock trace ownership and cleanup without invoking logman or WSB."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import sandbox_reset_trace_guard as trace
from sandbox_fixture_host import read_json


class TraceGuardTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.host = Path(directory.name)
        self.folder = self.host / 'guest-reset-trace'
        self.folder.mkdir()
        self.plan = {'sandbox_request_guid': 'test', 'session_name': 'ARK40-test',
                     'etl': str(self.folder / 'reset.etl')}

    def test_preexisting_name_refuses_creation(self):
        with patch.object(trace, 'call', return_value={'exit': 0, 'own_name_present': True}) as call:
            with self.assertRaisesRegex(ValueError, 'ownership'):
                trace.guard(self.plan, self.folder)
        self.assertEqual([item.args[2] for item in call.call_args_list], ['inventory'])

    def test_ambiguous_creation_never_stops_other_output(self):
        absent = {'exit': 0, 'own_name_present': False}
        other = {'exit': 0, 'stdout': r'ARK40-test C:\unrelated.etl'}
        with patch.object(trace, 'call', side_effect=[absent, {'exit': None}, other, other, other, absent]) as call:
            self.assertEqual(trace.guard(self.plan, self.folder), 1)
        self.assertNotIn('stop', [item.args[2] for item in call.call_args_list])
        self.assertEqual(read_json(self.folder / 'trace-receipt.json')['trace_cleanup'], 'unconfirmed')

    def test_owned_trace_stops_and_checks_absence(self):
        observed = []

        def result(plan, folder, operation, tag):
            observed.append(operation)
            if operation == 'inventory':
                return {'exit': 0, 'own_name_present': False}
            if tag == 'trace-query':
                cli = self.host / 'cli-test'
                cli.mkdir()
                (cli / '02-start.json').write_text('{}', encoding='utf-8')
                return {'exit': 0, 'stdout': f"{plan['session_name']} {plan['etl']}"}
            if tag == 'trace-query-final':
                return {'exit': 1, 'stdout': ''}
            if operation == 'stop':
                Path(plan['etl']).write_bytes(b'not a real ETL')
            return {'exit': 0}

        with patch.object(trace, 'call', side_effect=result), patch.object(trace.time, 'sleep'):
            self.assertEqual(trace.guard(self.plan, self.folder), 0)
        self.assertEqual(observed, ['inventory', 'create', 'query', 'stop', 'query', 'inventory'])
        receipt = read_json(self.folder / 'trace-receipt.json')
        self.assertEqual(receipt['trace_cleanup'], 'absent_confirmed')
        self.assertEqual(receipt['status'], 'trace_retained')


if __name__ == '__main__':
    unittest.main()
