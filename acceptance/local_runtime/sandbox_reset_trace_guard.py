"""Prepare a saved, expiring PLA collector for one separately authorized Sandbox start."""

import argparse
import ctypes as ct
from datetime import datetime, timezone
import json
import ntpath
import os
from pathlib import Path
import subprocess
import sys
import time
from uuid import uuid4
from xml.etree import ElementTree as ET

import sandbox_fixture_host
from sandbox_fixture_host import execute, load_plan, own_file, read_json, record_output, secure_dir, sha256, write_json


PROVIDERS = (
    ('Microsoft-Windows-Hyper-V-Compute', '{17103E3F-3C6E-4677-BB17-3B267EB5BE57}', '0xE000000000000000'),
    ('Microsoft-Windows-Hyper-V-Chipset', '{DE9BA731-7F33-4F44-98C9-6CAC856B9F83}', '0xC000000000000000'),
    ('Microsoft-Windows-Hyper-V-CrashDump', '{C7C9E4F7-C41D-5C68-F104-D72A920016C7}', '0xC000000000000000'),
)
DURATIONS = {'probe': 12, 'capture': 25}
MAX_MB = 16
GRACE = 8
COMMAND_SECONDS = 5
STOP_SECONDS = 8
PROBE_PROCESS_SECONDS = 24
ADMISSION_RESERVE = 10
LIVE_SAMPLE_SECONDS = 2
READBACK_INTERVAL = 1
# Sequential, append, new-file, non-stoppable, real-time, buffering, private, KiB, system and triage dump.
DISALLOWED_LOG_MODES = 0x82002D4D
HELPER = Path(__file__).with_name('sandbox_reset_trace_pla.ps1')
ERRORS = (OSError, ValueError, RuntimeError, KeyError, TypeError, ET.ParseError, KeyboardInterrupt)


def stamp():
    return {'utc': datetime.now(timezone.utc).isoformat(), 'monotonic': time.monotonic()}


def add_xml(node, values):
    for key, value in values.items():
        ET.SubElement(node, key).text = str(value)


def dcs_xml(spec):
    config = ET.Element('DataCollectorSet')
    add_xml(config, {
        'Description': spec['marker'], 'Duration': spec['duration'], 'RootPath': spec['root'],
        'Segment': 0, 'SegmentMaxSize': MAX_MB, 'SegmentMaxDuration': 0, 'SchedulesEnabled': 0,
        'SubdirectoryFormat': 0, 'StopOnCompletion': 0,
    })
    add_xml(ET.SubElement(config, 'DataManager'), {'Enabled': 0})
    collector = ET.SubElement(config, 'TraceDataCollector')
    add_xml(collector, {
        # PLA stores the base name and adds .etl to the trace output path.
        'Name': spec['name'], 'FileName': 'reset', 'FileNameFormat': 0, 'LogAppend': 0,
        'LogCircular': 1, 'LogOverwrite': 0, 'SessionName': spec['name'], 'StreamMode': 1,
        'BufferSize': 64, 'MinimumBuffers': 8, 'MaximumBuffers': 32, 'FlushTimer': 1, 'ClockType': 1,
    })
    for _, guid, mask in PROVIDERS:
        provider = ET.SubElement(collector, 'TraceDataProvider')
        add_xml(provider, {'Guid': guid})
        add_xml(ET.SubElement(provider, 'Level'), {'ValueMapType': 1, 'Value': 6})
        add_xml(ET.SubElement(provider, 'KeywordsAny'), {'ValueMapType': 2, 'Value': int(mask, 16)})
    ET.indent(config)
    return ET.tostring(config, encoding='utf-8', xml_declaration=True) + b'\n'


def make_plan(run_id, sandbox_sha):
    sandbox, run = load_plan(run_id, sandbox_sha)
    if sandbox.get('kind') != 'unmapped-start' or set(sandbox['arguments']) != {'list', 'start', 'stop'}:
        raise ValueError('Requires the sealed unmapped start-only plan')
    folder = run / 'host' / 'guest-reset-pla'
    powershell = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32' / 'WindowsPowerShell' / 'v1.0' / 'powershell.exe'
    roles = {}
    for role, duration in DURATIONS.items():
        root = folder / role
        name = f'ARK40-{run_id}-{role}'
        spec = {'name': name, 'root': str(root), 'etl': str(root / 'reset.etl'), 'duration': duration,
                'marker': f'{name}:{sandbox_sha.lower()}'}
        spec['arguments'] = {
            op: [str(powershell), '-NoLogo', '-NoProfile', '-NonInteractive', '-WindowStyle', 'Hidden',
                 '-ExecutionPolicy', 'Bypass', '-File', HELPER.name, '-Operation', op, '-Name', name,
                 '-Marker', spec['marker'], '-Root', str(root), '-XmlPath', str(root / 'dcs.xml')]
            for op in ('inspect', 'create', 'start', 'stop', 'delete')
        }
        roles[role] = spec
    return {
        'schema': 2, 'sandbox_request_guid': run_id, 'sandbox_plan_sha256': sandbox_sha.lower(),
        'guard_sha256': sha256(Path(__file__)), 'helper_sha256': sha256(HELPER),
        'sandbox_host_sha256': sha256(Path(sandbox_fixture_host.__file__)),
        'roles': roles, 'max_mb_per_etl': MAX_MB, 'providers': [list(provider) for provider in PROVIDERS],
        'timeouts_seconds': {'pla_call': COMMAND_SECONDS, 'stop': STOP_SECONDS, 'expiry_grace': GRACE,
                             'probe_controller': PROBE_PROCESS_SECONDS, 'admission_reserve': ADMISSION_RESERVE,
                             'live_sample_age': LIVE_SAMPLE_SECONDS, 'readback_interval': READBACK_INTERVAL},
        'readback': 'ControlTraceW(0, exact session name, EVENT_TRACE_CONTROL_QUERY)',
        'bootstrap_observation': 'not_executed', 'runtime_ready': False,
    }, folder


def exclusive_json(path, data):
    with path.open('x', encoding='utf-8') as stream:
        json.dump(data, stream)
        stream.write('\n')
        stream.flush()
        os.fsync(stream.fileno())


# EVENT_TRACE_PROPERTIES v1, Windows x64. The WNODE_HEADER union fields here are zero-initialized.
class TraceProperties(ct.Structure):
    _fields_ = [('wnode_size', ct.c_uint32), ('provider_id', ct.c_uint32),
                ('historical_context', ct.c_uint64), ('timestamp', ct.c_int64), ('guid', ct.c_byte * 16),
                ('client_context', ct.c_uint32), ('flags', ct.c_uint32)] + [
                    (field, ct.c_uint32) for field in (
                        'buffer_size', 'min_buffers', 'max_buffers', 'max_file_size', 'log_mode', 'flush_timer',
                        'enable_flags', 'age_limit', 'number', 'free', 'events_lost', 'written', 'log_lost',
                        'realtime_lost')
                ] + [('thread', ct.c_void_p), ('file_offset', ct.c_uint32), ('name_offset', ct.c_uint32)]


def query_trace(name):
    query = ct.WinDLL('advapi32.dll').ControlTraceW
    query.argtypes = (ct.c_uint64, ct.c_wchar_p, ct.POINTER(TraceProperties), ct.c_uint32)
    query.restype = ct.c_uint32
    size = ct.sizeof(TraceProperties)
    string_bytes = 1024 * ct.sizeof(ct.c_wchar)
    buffer = ct.create_string_buffer(size + 2 * string_bytes)
    properties = TraceProperties.from_buffer(buffer)
    properties.wnode_size = len(buffer)
    properties.name_offset = size
    properties.file_offset = size + string_bytes
    code = query(0, name, ct.byref(properties), 0)  # EVENT_TRACE_CONTROL_QUERY
    result = {'code': code}
    if code == 0:
        if properties.file_offset != size + string_bytes:
            raise ValueError('Unexpected ETW log filename offset')
        address = ct.addressof(buffer) + properties.file_offset
        result.update(etl=ct.wstring_at(address, 1024).split('\x00', 1)[0],
                      mode=properties.log_mode, max_mb=properties.max_file_size,
                      events_lost=properties.events_lost, buffers_lost=properties.log_lost)
    return result


def local_path(path):
    for prefix in ('\\\\?\\', '\\??\\'):
        if path.startswith(prefix):
            return ntpath.normcase(ntpath.normpath(path[len(prefix):]))
    return ntpath.normcase(ntpath.normpath(path))


def dcs_mismatch(xml, spec):
    actual = ET.fromstring(xml)
    expected = ET.fromstring(dcs_xml(spec))
    collectors = [node.tag for node in actual if node.tag.endswith('DataCollector')]
    if (collectors != ['TraceDataCollector'] or actual.findall('Schedule') or actual.findtext('Task')
            or actual.findtext('Subdirectory')):
        return 'DataCollectorSet collector, schedule, task or subdirectory layout'

    def first_field_mismatch(wanted, found):
        for child in wanted:
            if len(child):
                continue
            value = found.findtext(child.tag)
            if child.tag in ('RootPath', 'FileName'):
                if value is None or local_path(value) != local_path(child.text):
                    return child.tag
            elif child.text.isdecimal():
                if value in ('true', 'True'):
                    value = '1'
                if value in ('false', 'False'):
                    value = '0'
                if value is None or int(value) not in ((1, -1) if child.tag == 'LogCircular' else (int(child.text),)):
                    return child.tag
            elif value != child.text:
                return child.tag
        return None

    def providers(root):
        values = []
        for node in root.findall('TraceDataCollector/TraceDataProvider'):
            if node.findtext('FilterEnabled', '0').casefold() not in ('0', 'false'):
                return []
            mask = int(node.findtext('KeywordsAny/Value'), 0) & ((1 << 64) - 1)
            required = int(node.findtext('KeywordsAll/Value', '0') or '0', 0)
            if required:
                return []
            values.append((node.findtext('Guid').strip('{}').lower(), mask, int(node.findtext('Level/Value'))))
        return sorted(values)

    for section in ('', 'DataManager', 'TraceDataCollector'):
        path = f'DataCollectorSet/{section}' if section else 'DataCollectorSet'
        found = actual.find(section) if section else actual
        if found is None:
            return path
        field = first_field_mismatch(expected.find(section) if section else expected, found)
        if field:
            return f'{path}/{field}'
    if providers(expected) != providers(actual):
        return 'DataCollectorSet/TraceDataCollector/TraceDataProvider'
    return None


def matches_dcs(xml, spec):
    return dcs_mismatch(xml, spec) is None


class Collector:
    def __init__(self, spec):
        self.spec = spec
        self.folder = Path(spec['root'])

    def file(self, name):
        return self.folder / f'{name}.json'

    def mark(self, name, data):
        exclusive_json(self.file(name), {'name': self.spec['name'], 'marker': self.spec['marker'], **data})

    def read(self, name):
        path = self.file(name)
        own_file(path)
        value = read_json(path)
        if value['name'] != self.spec['name'] or value['marker'] != self.spec['marker']:
            raise ValueError(f'Receipt does not belong to this collector: {name}')
        return value

    def call(self, operation):
        command = list(self.spec['arguments'][operation])
        command[command.index('-File') + 1] = str(HELPER)
        data = {'operation': operation, 'begin': stamp(), 'exit': None, 'error': None}
        stdout = stderr = b''
        try:
            result = subprocess.run(command, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW,
                                    timeout=STOP_SECONDS if operation == 'stop' else COMMAND_SECONDS)
            data['exit'] = result.returncode
            stdout, stderr = result.stdout, result.stderr
        except subprocess.TimeoutExpired as error:
            data['error'] = 'timeout'
            stdout, stderr = error.stdout or b'', error.stderr or b''
        except OSError as error:
            data['error'] = str(error)
        data['end'] = stamp()
        record_output(data, 'stdout', stdout)
        record_output(data, 'stderr', stderr)
        write_json(self.file(f'{operation}-{uuid4().hex}'), data)
        return data

    def checked_call(self, operation):
        result = self.call(operation)
        if result['exit'] != 0:
            if operation == 'create' and 'HRESULT=0x803000B7' in result['stderr']:
                self.mark('create-collision', {'time': stamp()})
            raise RuntimeError(f'PLA {operation} failed: {result["error"] or result["stderr"].strip() or result["exit"]}')
        return result

    def dcs(self):
        data = json.loads(self.checked_call('inspect')['stdout'])
        if data['state'] not in ('absent', 'foreign', 'owned'):
            raise ValueError('Unrecognized PLA query state')
        return data

    def active(self):
        data = {'begin': stamp(), **query_trace(self.spec['name']), 'end': stamp()}
        if data['code'] == 0 and local_path(data['etl']) != local_path(self.spec['etl']):
            write_json(self.file(f'etw-{uuid4().hex}'), {'code': 0, 'foreign_path': True, 'time': data['end']})
            raise RuntimeError('Trace name belongs to a different path')
        write_json(self.file(f'etw-{uuid4().hex}'), data)
        if data['code'] == 4201:  # ERROR_WMI_INSTANCE_NOT_FOUND
            return None
        if data['code'] != 0:
            raise RuntimeError(f'Exact ETW query failed: {data["code"]}')
        return data

    def both_absent(self):
        if self.dcs()['state'] != 'absent' or self.active() is not None:
            raise RuntimeError('Saved DCS or live ETW still present')

    def check_cancel(self):
        if (self.folder.parent / 'cancel.request').exists() or self.file('recovery-intent').exists():
            raise RuntimeError('Cancellation or recovery requested')

    def start(self):
        self.check_cancel()
        self.both_absent()
        if list(self.folder.glob('*.etl')):
            raise ValueError('Existing ETL evidence')
        self.mark('create-intent', {'preflight': 'both_absent', 'time': stamp()})
        self.checked_call('create')
        self.mark('create-completed', {'time': stamp()})
        saved = self.dcs()
        if saved['state'] != 'owned':
            raise RuntimeError('Saved DCS ownership did not match the seal')
        if saved['status'] != 0:
            raise RuntimeError('Saved DCS was not stopped before native start')
        mismatch = dcs_mismatch(saved['xml'], self.spec)
        if mismatch:
            raise RuntimeError(f'Saved DCS field {mismatch} did not match the seal')
        self.check_cancel()
        if self.active() is not None:
            raise RuntimeError('Trace name occupied before native start')
        self.mark('start-intent', {'time': stamp()})
        native = self.checked_call('start')
        self.mark('start-completed', {'begin': native['begin'], 'end': native['end']})
        self.require_active()
        return self.read('start-completed')

    def require_active(self):
        live = self.active()
        if live is None:
            raise RuntimeError('Live circular 16 MiB trace could not be verified')
        self.check_live(live)
        return live

    def check_live(self, live):
        if live['max_mb'] != MAX_MB or not live['mode'] & 2 or live['mode'] & DISALLOWED_LOG_MODES:
            raise RuntimeError('Live circular 16 MiB trace could not be verified')

    def await_expiry(self, started, publish_live=None):
        earliest = started['begin']['monotonic'] + self.spec['duration']
        deadline = started['end']['monotonic'] + self.spec['duration'] + GRACE
        max_reads = self.spec['duration'] + GRACE + 1
        for _ in range(max_reads):
            if time.monotonic() >= deadline:
                break
            self.check_cancel()
            live = self.active()
            if live is None:
                ended = stamp()
                if not earliest - 1 <= ended['monotonic'] <= deadline:
                    raise RuntimeError('ETW disappeared outside the native expiry observation window')
                return ended
            self.check_live(live)
            if publish_live is not None:
                publish_live(live)
            time.sleep(min(READBACK_INTERVAL, max(0, deadline - time.monotonic())))
        raise RuntimeError('ETW still active after native duration and readback grace')

    def clean(self, natural=False):
        saved = self.dcs()
        live = self.active()
        if not self.file('create-intent').exists():
            if saved['state'] == 'absent' and live is None:
                return 'absent_confirmed'
            raise RuntimeError('No owned create intent for this name')
        self.read('create-intent')
        if self.file('create-collision').exists():
            raise RuntimeError('Native create reported an existing DCS; ownership is unresolved')
        uncertain = any(self.file(f'{op}-intent').exists() and not self.file(f'{op}-completed').exists()
                        for op in ('create', 'start'))
        if saved['state'] == 'owned':
            collector = ET.fromstring(saved['xml']).find('TraceDataCollector')
            if collector is None or collector.findtext('SessionName') != self.spec['name']:
                raise RuntimeError('Saved DCS does not bind the exact ETW name')
            if live is not None or saved['status'] != 0:
                if natural or live is None or saved['status'] != 1 or not self.file('start-intent').exists():
                    raise RuntimeError('Saved DCS and ETW state do not establish a safe stop')
                self.read('start-intent')
                self.checked_call('stop')
                if self.active() is not None or self.dcs()['status'] != 0:
                    raise RuntimeError('Stop did not read back as inactive')
            self.checked_call('delete')
        self.both_absent()
        return 'mutation_uncertain' if uncertain else 'absent_confirmed'

    def etl(self):
        path = Path(self.spec['etl'])
        own_file(path)
        size = path.stat().st_size
        if not 0 < size <= MAX_MB * 1024 * 1024:
            raise RuntimeError(f'Unexpected ETL size: {size}')
        return {'bytes': size, 'sha256': sha256(path)}


def finish(collector, receipt, natural):
    try:
        receipt['cleanup'] = collector.clean(natural=natural)
    except ERRORS as error:
        receipt.update(cleanup='unconfirmed', cleanup_error=str(error) or type(error).__name__)
    receipt['finished'] = stamp()


def probe(collector, arguments):
    collector.mark('probe-dispatch', {'pid': os.getpid(), 'time': stamp()})
    receipt = {'status': 'failed', 'first_error': None}
    natural = False
    try:
        result = subprocess.run([sys.executable, '-B', __file__, 'probe-controller', *arguments],
                                timeout=PROBE_PROCESS_SECONDS, creationflags=subprocess.CREATE_NO_WINDOW)
        receipt.update(controller_exit=stamp(), controller_code=result.returncode)
        if result.returncode:
            detail = collector.read('controller-failure')['first_error'] if collector.file('controller-failure').exists() else None
            raise RuntimeError(detail or f'Probe controller exited {result.returncode}')
        started = collector.read('start-completed')
        receipt['active_after_controller_exit'] = collector.require_active()
        receipt['absent_observed'] = collector.await_expiry(started)
        natural = True
    except (subprocess.TimeoutExpired, *ERRORS) as error:
        receipt['first_error'] = str(error) or type(error).__name__
    finish(collector, receipt, natural)
    if natural and receipt['cleanup'] == 'absent_confirmed':
        try:
            receipt['etl'] = collector.etl()
            receipt['status'] = 'passed'
        except ERRORS as error:
            receipt['first_error'] = str(error) or type(error).__name__
    collector.mark('probe-receipt', receipt)
    return int(receipt['status'] != 'passed')


def require_probe(probe_collector):
    result = probe_collector.read('probe-receipt')
    if result['status'] != 'passed' or result['cleanup'] != 'absent_confirmed':
        raise RuntimeError('Native expiry and probe cleanup were not proven')


def capture(collector, probe_collector):
    require_probe(probe_collector)
    probe_collector.both_absent()
    host = collector.folder.parent.parent
    if (host / 'start-intent.json').exists():
        raise ValueError('WSB evidence already exists')
    collector.mark('capture-dispatch', {'time': stamp()})
    receipt = {'status': 'failed', 'first_error': None}
    natural = False
    try:
        started = collector.start()
        cutoff = started['begin']['monotonic'] + collector.spec['duration'] - ADMISSION_RESERVE
        if time.monotonic() >= cutoff:
            raise RuntimeError('Insufficient remaining native collection time for WSB admission')

        def publish_live(live):
            write_json(collector.file('live'), {'name': collector.spec['name'], 'marker': collector.spec['marker'],
                                               'time': live['end']})

        publish_live(collector.require_active())
        collector.mark('trace-ready', {'admit_before_monotonic': cutoff, 'time': stamp()})
        print('Trace ready; ordinary console may submit the sealed WSB action', flush=True)
        receipt['absent_observed'] = collector.await_expiry(started, publish_live=publish_live)
        natural = True
    except ERRORS as error:
        receipt['first_error'] = str(error) or type(error).__name__
    collector.mark('trace-closed', {'time': stamp()})
    finish(collector, receipt, natural)
    if natural and receipt['cleanup'] == 'absent_confirmed':
        try:
            receipt['etl'] = collector.etl()
            starts = list(host.glob('cli-*/??-start.json'))
            if len(starts) != 1:
                raise RuntimeError('Exactly one WSB start receipt is required to correlate this trace')
            own_file(starts[0])
            launch = datetime.fromisoformat(read_json(starts[0])['started_utc'])
            if not datetime.fromisoformat(started['end']['utc']) <= launch <= datetime.fromisoformat(
                    receipt['absent_observed']['utc']):
                raise RuntimeError('WSB start receipt falls outside the trace observation window')
            receipt.update(status='trace_retained', sandbox_start_receipt=str(starts[0].relative_to(host)))
        except ERRORS as error:
            receipt['first_error'] = str(error) or type(error).__name__
    collector.mark('capture-receipt', receipt)
    return int(receipt['status'] != 'trace_retained')


def admit(collector, probe_collector):
    require_probe(probe_collector)
    collector.check_cancel()
    ready = collector.read('trace-ready')
    if collector.file('trace-closed').exists() or time.monotonic() >= ready['admit_before_monotonic']:
        raise RuntimeError('No open capture admission window')
    sample = collector.read('live')['time']
    utc_age = (datetime.now(timezone.utc) - datetime.fromisoformat(sample['utc'])).total_seconds()
    if not 0 <= time.monotonic() - sample['monotonic'] <= LIVE_SAMPLE_SECONDS or not 0 <= utc_age <= LIVE_SAMPLE_SECONDS:
        raise RuntimeError('No fresh live ETW readback from the capture controller')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('prepare', 'verify', 'probe', 'probe-controller', 'capture', 'sandbox',
                                         'recover'))
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--sandbox-plan-sha256', required=True)
    parser.add_argument('--trace-plan-sha256')
    parser.add_argument('--role', choices=DURATIONS)
    args = parser.parse_args()
    plan, folder = make_plan(args.run_id, args.sandbox_plan_sha256)
    sealed = folder / 'trace-plan.json'
    collectors = {role: Collector(spec) for role, spec in plan['roles'].items()}
    if args.mode == 'prepare':
        folder.mkdir()
        for collector in collectors.values():
            collector.folder.mkdir()
            (collector.folder / 'dcs.xml').write_bytes(dcs_xml(collector.spec))
        write_json(sealed, plan)
        print(json.dumps({'trace_plan_sha256': sha256(sealed), 'plan': str(sealed)}))
        return 0
    secure_dir(folder)
    own_file(sealed)
    if sha256(sealed) != args.trace_plan_sha256 or read_json(sealed) != plan:
        raise ValueError('Trace plan or source hashes changed')
    for collector in collectors.values():
        secure_dir(collector.folder)
        xml = collector.folder / 'dcs.xml'
        own_file(xml)
        if xml.read_bytes() != dcs_xml(collector.spec):
            raise ValueError('DCS XML changed')
    if args.mode == 'verify':
        print('Trace plan, sources and both DCS XML files verified; no native operations invoked')
        return 0
    probe_collector = collectors['probe']
    capture_collector = collectors['capture']
    if args.mode == 'probe':
        return probe(probe_collector, ['--run-id', args.run_id, '--sandbox-plan-sha256', args.sandbox_plan_sha256,
                                       '--trace-plan-sha256', args.trace_plan_sha256])
    if args.mode == 'probe-controller':
        if probe_collector.read('probe-dispatch')['pid'] != os.getppid():
            raise ValueError('Probe controller requires the supervising process')
        try:
            probe_collector.start()
        except ERRORS as error:
            probe_collector.mark('controller-failure', {'first_error': str(error) or type(error).__name__})
            return 1
        return 0  # Deliberately exit with a live native DCS and no controller stop/finally.
    if args.mode == 'capture':
        return capture(capture_collector, probe_collector)
    if args.mode == 'sandbox':
        admit(capture_collector, probe_collector)
        sandbox, run = load_plan(args.run_id, args.sandbox_plan_sha256)
        return execute(sandbox, run, before_start=lambda: admit(capture_collector, probe_collector))
    if args.role is None:
        parser.error('recover requires --role probe or --role capture')
    collector = collectors[args.role]
    if not collector.file('recovery-intent').exists():
        collector.mark('recovery-intent', {'time': stamp()})
    receipt = {}
    finish(collector, receipt, natural=False)
    collector.mark(f'recovery-{uuid4().hex}', receipt)
    print(json.dumps(receipt))
    return int(receipt['cleanup'] != 'absent_confirmed')


if __name__ == '__main__':
    raise SystemExit(main())
