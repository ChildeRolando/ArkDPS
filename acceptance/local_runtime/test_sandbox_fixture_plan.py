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

    def check_execute_failure(self, reply, lists, expected_operations, acknowledged):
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
            self.assertEqual(evidence['cleanup']['status'], 'absent_confirmed')
            self.assertEqual((run / 'host' / 'start-ack.json').is_file(), acknowledged)
            self.assertEqual(cli.operations, expected_operations)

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
