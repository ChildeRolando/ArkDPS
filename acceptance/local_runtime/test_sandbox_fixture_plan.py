"""Static argument and ownership tests. This file never invokes wsb or a fixture executable."""

import base64
import ctypes
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

import sandbox_fixture_host as host


OWN = '042143c9-e743-4c84-8059-610856c28621'
OTHER = '32b4584a-bd76-4d09-b408-d771ff1c4dbe'


class FakeCli:
    def __init__(self, reads, start=None, stop=0, execute=0):
        self.reads = iter(reads)
        self.results = {'start': start, 'stop': {'exit': stop}, 'execute': {'exit': execute}}
        self.operations = []

    def call(self, operation):
        self.operations.append(operation)
        return self.results[operation]

    def list(self):
        self.operations.append('list')
        result = next(self.reads)
        if isinstance(result, Exception):
            raise result
        return result


class SandboxFixturePlanTests(unittest.TestCase):
    def test_fixed_mounts_and_commands(self):
        run = host.run_paths(OWN)
        commands, plain = host.arguments(run, OWN, 'a' * 64)
        self.assertEqual(commands['list'], ['list', '--raw'])
        self.assertEqual(commands['stop'], ['stop', '--id', OWN, '--raw'])
        start = commands['start']
        self.assertEqual(start[:4], ['start', '--id', OWN, '--config'])
        self.assertEqual(start[5:], ['--raw'])
        xml = ET.fromstring(start[4])
        self.assertEqual(xml.tag, 'Configuration')
        self.assertEqual({node.tag: node.text for node in xml if node.tag != 'MappedFolders'}, {
            'Networking': 'Disable', 'ClipboardRedirection': 'Disable', 'AudioInput': 'Disable',
            'VideoInput': 'Disable', 'PrinterRedirection': 'Disable', 'vGPU': 'Disable', 'MemoryInMB': '4096',
        })
        self.assertEqual([[item.findtext(key) for key in ('HostFolder', 'SandboxFolder', 'ReadOnly')]
                          for item in xml.find('MappedFolders')], [
            [str(run / 'input'), host.GUEST_INPUT, 'true'], [str(run / 'output'), host.GUEST_OUTPUT, 'false'],
        ])
        execute = commands['execute']
        self.assertEqual(execute[:4], ['exec', '--id', OWN, '-c'])
        self.assertEqual(execute[5:], ['-r', 'System', '-d', 'C:\\', '--raw'])
        self.assertEqual(base64.b64decode(execute[4].split()[-1]).decode('utf-16-le'), plain)
        self.assertIn(' -ExecutionPolicy Bypass -EncodedCommand ', execute[4])
        self.assertLess(len(execute[4]), 32767)
        self.assertLess(plain.index('Copy-Item'), plain.index("& (Join-Path $localRoot"))

    def test_known_inventory_envelope_and_exact_ids(self):
        self.assertEqual(host.list_ids('{"WindowsSandboxEnvironments":[]}'), [])
        result = json.dumps({'WindowsSandboxEnvironments': [{'Id': '{' + OWN.upper() + '}'}]})
        self.assertEqual(host.list_ids(result), [OWN])
        self.assertEqual(host.start_id(json.dumps({'WindowsSandboxEnvironment': {'Id': OWN}})), OWN)
        with self.assertRaises(ValueError):
            host.list_ids(json.dumps({'WindowsSandboxEnvironments': [{'Name': OWN}]}))
        with self.assertRaises(ValueError):
            host.list_ids(json.dumps({'WindowsSandboxEnvironments': [OWN, OWN]}))

    @unittest.skipUnless(os.name == 'nt', 'Win32 argument round-trip')
    def test_windows_argument_roundtrip(self):
        commands, _ = host.arguments(host.run_paths(OWN), OWN, 'b' * 64)
        api = ctypes.windll.shell32.CommandLineToArgvW
        api.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_int)]
        api.restype = ctypes.POINTER(ctypes.c_wchar_p)
        free = ctypes.windll.kernel32.LocalFree
        free.argtypes = [ctypes.c_void_p]
        free.restype = ctypes.c_void_p
        for arguments in commands.values():
            expected = [str(host.WSB), *arguments]
            count = ctypes.c_int()
            result = api(subprocess.list2cmdline(expected), ctypes.byref(count))
            self.assertTrue(result)
            try:
                self.assertEqual(result[:count.value], expected)
            finally:
                free(result)

    def test_uncertain_start_never_selects_unrelated_instance(self):
        cli = FakeCli([[OTHER], [], ValueError('unreadable')])
        result = host.release(cli, OWN, False, attempts=3, pause=lambda _: None)
        self.assertEqual(result['status'], 'start_outcome_uncertain')
        self.assertNotIn('stop', cli.operations)

    def test_uncertain_start_cleans_only_exact_id_seen(self):
        cli = FakeCli([[OTHER], [OTHER, OWN], [OTHER], [OTHER]])
        result = host.release(cli, OWN, False, attempts=4, pause=lambda _: None)
        self.assertEqual(result, {'status': 'absent_confirmed', 'stop_attempts': 1, 'confirmed_absent_reads': 2})
        self.assertEqual(cli.operations, ['list', 'list', 'stop', 'list', 'list'])

    def test_stop_timeout_requires_readback(self):
        cli = FakeCli([[OWN], [OWN], [OWN], ValueError('unreadable'), [OWN]], stop=None)
        result = host.release(cli, OWN, True, pause=lambda _: None)
        self.assertEqual(result['status'], 'cleanup_unconfirmed')
        self.assertEqual(cli.operations.count('stop'), 2)

    def test_started_but_not_listed_still_attempts_exact_stop(self):
        cli = FakeCli([[], [], []], stop=None)
        result = host.release(cli, OWN, True, attempts=3, pause=lambda _: None)
        self.assertEqual(result['status'], 'cleanup_unconfirmed')
        self.assertEqual(cli.operations, ['list', 'stop', 'list', 'list'])

    def test_previously_observed_owned_instance_already_gone(self):
        cli = FakeCli([[], [OTHER]])
        result = host.release(cli, OWN, True, attempts=2, pause=lambda _: None, seen=True)
        self.assertEqual(result['status'], 'absent_confirmed')
        self.assertEqual(cli.operations, ['list', 'list'])

    def test_preexisting_instance_is_never_touched(self):
        cli = FakeCli([[OTHER]])
        with patch.object(host, 'check_inputs'), patch.object(host, 'Cli', return_value=cli):
            with self.assertRaisesRegex(ValueError, 'already listed'):
                host.execute({'run_id': OWN}, Path('.'))
        self.assertEqual(cli.operations, ['list'])

    def check_execute_failure(self, reply, lists, expected_operations, acknowledged,
                              cleanup='absent_confirmed'):
        cli = FakeCli(lists, start=reply, execute=None)
        original = host.release
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory)
            (run / 'host').mkdir()
            with patch.object(host, 'check_inputs'), patch.object(host, 'Cli', return_value=cli), patch.object(
                host, 'release', side_effect=lambda client, run_id, acknowledged, **options: original(
                    client, run_id, acknowledged, pause=lambda _: None, **options)
            ):
                self.assertEqual(host.execute({'run_id': OWN}, run), 1)
            evidence = host.read_json(run / 'host' / 'run-receipt.json')
            self.assertEqual(evidence['status'], 'failed')
            self.assertEqual(evidence['cleanup']['status'], cleanup)
            self.assertEqual((run / 'host' / 'start-ack.json').is_file(), acknowledged)
            self.assertEqual(cli.operations, expected_operations)
            return evidence

    def test_hcs_start_failure_wins_over_empty_stdout_and_empty_lists(self):
        with patch.object(host, 'start_id', side_effect=AssertionError('failed stdout parsed')):
            receipt = self.check_execute_failure(
                {'exit': 2151088390, 'stdout': '', 'stderr': '虚拟机或容器意外退出 (0x80370106)'},
                [[]] * 6, ['list', 'start'] + ['list'] * 5, False, 'start_outcome_uncertain',
            )
        self.assertEqual(receipt['start'], {
            'exit': 2151088390, 'exit_hex': '0x80370106', 'hresult': '0x80370106', 'cli_error': None,
        })
        self.assertIn('HRESULT=0x80370106', receipt['error'])
        self.assertEqual(receipt['cleanup']['stop_attempts'], 0)

    def test_unexpected_success_schema_keeps_other_instance_unowned(self):
        receipt = self.check_execute_failure(
            {'exit': 0, 'stdout': json.dumps({'Unexpected': OTHER})},
            [[], [OTHER], [OTHER], [], [], []],
            ['list', 'start'] + ['list'] * 5, False, 'start_outcome_uncertain',
        )
        self.assertIn('exited 0 but its stdout did not contain a recognized ID', receipt['error'])

    @unittest.skipUnless(os.name == 'nt', 'Win32 native process flags')
    def test_cli_keeps_localized_raw_bytes_and_stops_only_requested_id(self):
        raw = '虚拟机或容器意外退出 (0x80370106)\r\n'.encode('cp936')
        commands = host.lifecycle_arguments(OWN, '<Configuration />')
        inventory = lambda rows: json.dumps({'WindowsSandboxEnvironments': rows}).encode('ascii')
        replies = [
            subprocess.CompletedProcess([], 2151088390, b'', raw),
            subprocess.CompletedProcess([], 0, inventory([OTHER, OWN]), b''),
            subprocess.CompletedProcess([], 0, b'', b''),
            subprocess.CompletedProcess([], 0, inventory([OTHER]), b''),
            subprocess.CompletedProcess([], 0, inventory([OTHER]), b''),
        ]
        with tempfile.TemporaryDirectory() as directory, patch.object(
            host.subprocess, 'run', side_effect=replies,
        ) as invoke, patch.object(host.locale, 'getpreferredencoding', return_value='cp936'):
            run = Path(directory)
            (run / 'host').mkdir()
            cli = host.Cli({'cli': str(host.WSB), 'arguments': commands}, run)
            cli.call('start')
            recorded = host.read_json(cli.logs / '01-start.json')
            self.assertEqual(base64.b64decode(recorded['stdout_b64']), b'')
            self.assertEqual(base64.b64decode(recorded['stderr_b64']), raw)
            self.assertEqual(recorded['stderr'], raw.decode('cp936'))
            self.assertEqual(host.release(cli, OWN, False, pause=lambda _: None)['status'], 'absent_confirmed')
            stops = [call.args[0] for call in invoke.call_args_list if call.args[0][1] == 'stop']
            self.assertEqual(stops, [[str(host.WSB), 'stop', '--id', OWN, '--raw']])

    @unittest.skipUnless(os.name == 'nt', 'Win32 native process flags')
    def test_cli_timeout_keeps_both_partial_streams(self):
        commands = host.lifecycle_arguments(OWN, '<Configuration />')
        stdout, stderr = b'partial\x00', b'partial\xff'
        with tempfile.TemporaryDirectory() as directory, patch.object(
            host.subprocess, 'run', side_effect=subprocess.TimeoutExpired([], 90, output=stdout, stderr=stderr),
        ):
            run = Path(directory)
            (run / 'host').mkdir()
            cli = host.Cli({'cli': str(host.WSB), 'arguments': commands}, run)
            record = cli.call('start')
            self.assertEqual(record['error'], 'timeout')
            self.assertIsNone(record['exit'])
            self.assertEqual(base64.b64decode(record['stdout_b64']), stdout)
            self.assertEqual(base64.b64decode(record['stderr_b64']), stderr)

    def test_control_starts_without_mapping_or_exec(self):
        baseline = {
            'run_id': OTHER, 'cli': str(host.WSB), 'timeouts_seconds': host.LIMITS,
            'arguments': host.lifecycle_arguments(OTHER, host.config_xml(host.run_paths(OTHER))),
        }
        commands = host.lifecycle_arguments(OWN, host.unmapped_xml(baseline, host.run_paths(OTHER)))
        self.assertEqual(set(commands), {'list', 'start', 'stop'})
        xml = ET.fromstring(commands['start'][4])
        self.assertEqual({node.tag: node.text for node in xml}, host.CONFIG)
        cli = FakeCli([[], [OWN], [OWN], [], []], start={'exit': 0, 'stdout': json.dumps({'Id': OWN})})
        original = host.release
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory)
            (run / 'host').mkdir()
            with patch.object(host, 'Cli', return_value=cli), patch.object(
                host, 'release', side_effect=lambda client, run_id, acknowledged, **options: original(
                    client, run_id, acknowledged, pause=lambda _: None, **options),
            ):
                self.assertEqual(host.execute({'run_id': OWN, 'kind': 'unmapped-start'}, run), 0)
            receipt = host.read_json(run / 'host' / 'run-receipt.json')
            self.assertEqual(receipt['status'], 'unmapped_start_observed')
            self.assertEqual(receipt['cleanup']['status'], 'absent_confirmed')
        self.assertEqual(cli.operations, ['list', 'start', 'list', 'list', 'stop', 'list', 'list'])

    def test_wrong_start_id_never_executes(self):
        self.check_execute_failure(
            {'exit': 0, 'stdout': json.dumps({'Id': OTHER})},
            [[], [OWN, OTHER], [OTHER], [OTHER]],
            ['list', 'start', 'list', 'stop', 'list', 'list'], False,
        )

    def test_guest_exec_timeout_stops_owned_sandbox(self):
        self.check_execute_failure(
            {'exit': 0, 'stdout': json.dumps({'Id': OWN})},
            [[], [OWN], [OWN], [], []],
            ['list', 'start', 'list', 'execute', 'list', 'stop', 'list', 'list'], True,
        )


if __name__ == '__main__':
    unittest.main()
