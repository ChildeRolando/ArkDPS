"""Prepare the fixed ARK-39 inputs for ARK-41 without running any payload."""

import argparse
import hashlib
import json
from pathlib import Path, PureWindowsPath
import re
import shutil
import stat
import sys
import tempfile
from zipfile import BadZipFile, ZipFile

from native_pc.internal_entry import portable_manifest
from native_pc.native_hook_source import _verify_portable_files, native_hook_binary
from native_pc.probe_native_pc import verify_build


LAB_ROOT = Path('D:/ArkDPS-ARK40/CN-2.8.01')
PREFLIGHT = 'ark39-preflight.json'
PREFLIGHT_SHA256 = '2d340ee93a60cb472662eb0487584a46aaad884a86594b08bd8c091ba8df6ebe'
REPRO = 'ark39-repro.md'
REPRO_SHA256 = '3cdedf82fd638942cbe7365538e6054c78dd7e8cb87c9856d5731af8bdf51ddf'
RC58_EVIDENCE = 'ark39-m1-coexistence-20261212.json'
RC58_EVIDENCE_SHA256 = 'a9683deb4ef188e9d17cb79411b2fec2cfc65ff698c40be3869ed4c8b281f8ee'
RC58_CANDIDATE = {
    'archive': 'ArkDPS-1.0.0-rc.58-win-x64.zip',
    'tag': 'v1.0.0-rc.58',
    'head': 'b0b2e7a4e6e31944a82a6e5226d8537334e03b84',
    'sha256': '8daa50b657ead1178dd76e693c505ba580f05e09b4d81928df76cf38499f8f42',
    'members_sha256': {
        'collector/app.py': '608d98d285cd313fbb7a7cd0958230e34e7adf9c245bbae0b3ca787e4a039280',
        'python/python.exe': '4d6f5f81a4bca11191c4c7c6b43632694d0a4ce74e068619d8fdc161d469859a',
        'collector/native_pc/native_event_runtime/ArkDPS.NativeEvents.dll':
            '404a2a6f3789929d3e230aa6fe8d9bc5a893048106853b2fa48c3fa558c01f10',
        'collector/native_pc/native_event_runtime/ArkDPS.NativeEvents.build.json':
            'c683e5d9a6bb281b4f56c7eb05872b995531ad04169c2b84086f4609fb96f6c3',
    },
}
RC58_SCENE = {'file': 'ark39-sk5.json',
              'sha256': '785559d549fb0a8afc3fdff427fd0bbc47c8dd97ae4bd4b627095655ed7bf3e7'}
# Deterministic inventory from the pinned archives, exclusions and frozen replay.
RC58_INVENTORY_SHA256 = '03c6dc0907e5761e51dbe71b2fcc3a7f3af05764723770c495101a158675101a'
NEXT_BATTLE_INVENTORY_SHA256 = 'd5af2aaccb5a84469cf7f96e3c72a822a455fbd6b8a3d6066e7a559c1101a408'
NEXT_BATTLE_PROFILE = 'ark41-next-battle'
# An unpublished build from the specified combination, separate from rc.58.
# The version label is shared; head, archive and payload digests are not.
NEXT_BATTLE_CANDIDATE = {
    'archive': 'ArkDPS-ark41-next-battle-17594bacd12d-win-x64.zip',
    'tag': 'v1.0.0-rc.58',
    'head': '17594bacd12d8f6dc7acd282050dc0f484f42e43',
    'sha256': '85c44300437276c0d8280b880a8b4673236fdd7c42472003c0d3b4918ab2261d',
    'members_sha256': {
        'collector/app.py': '608d98d285cd313fbb7a7cd0958230e34e7adf9c245bbae0b3ca787e4a039280',
        'python/python.exe': '4d6f5f81a4bca11191c4c7c6b43632694d0a4ce74e068619d8fdc161d469859a',
        'collector/native_pc/native_event_runtime/ArkDPS.NativeEvents.dll':
            '8bb88c9af0ca95e24cfa7da7ca63f8f26c044a8c88167173e4d30c3aba56c0db',
        'collector/native_pc/native_event_runtime/ArkDPS.NativeEvents.build.json':
            'cf65376f0455ffc17aa85f8a3a51dded17787d3bbd16ca4000e9eaef31cec690',
        'collector/event_probe_native_pc.js': 'e65955e9f10d52dbd936f2aa77a5c7509ca76769e97fb270e2b7613b410e004e',
        'collector/event_probe.py': '24563dbed0bbf7d4a1fb000f36d664272dfd776efacd57d33eea633abf725208',
        'collector/event_capture.py': '0b5dd43d28a3b45db2d6c4e962f5caf790a7215ab16c5d3c3862b9a089a65e1b',
        'collector/snapshot_adapter.py': '73c72896a6e85dbd1637b81412de158ac646e8c718f77fe3dc8c976b4784c02a',
        'collector/native_pc/native_hook_source.py': '988c1e35ff2e1b68680a7064711ca5c7e4f31c3047481c9580c0847a9e46c74d',
    },
}
# The historical packages are immutable, even as the product adds source files.
# The digest of the whole archive and the required members are checked independently.
_BUILD = 'collector/native_pc/native_event_runtime/ArkDPS.NativeEvents.build.json'
_RC56_SOURCES = (
    'engine.cpp', 'engine.h', 'engine_worker.h', 'engine_capture_lane.h', 'engine_capture_plan.h',
    'engine_capture_config.h', 'engine_capture_pipeline.h', 'engine_terminal_fence.h',
    'engine_capture_timing.h', 'capture_queue.h', 'capture_memory_budget.h', 'capture_spill_pool.h',
    'native_capture.cpp', 'native_capture.h', 'owned_replay_view.h', 'owned_replay_js.h',
    'owned_role_index.h', 'server.cpp', 'hooks.S', 'bridge.js', 'publication.js', 'cold_plan.js', 'build.py',
)
_RC58_SOURCES = _RC56_SOURCES + ('quickjs-2025-09-13-autoinit-retry.json',)
_ARCHIVED_LAYOUTS = {
    '4f144bf26e5920bebe79a4656f36b20194283cce': (
        'd8b85a7e5cab31b81518c7fa380f966208a718cb5efcd0876148021ee0b86eb6',
        'c166f30c13db97eb416f0f7913d11df80eb39d2f641f6985bb566ab4234f4c9d', _RC56_SOURCES),
    RC58_CANDIDATE['head']: (
        '241d9d72a690c81e83125b49c434cc964abac09c080116ddd7ba92abadca8752',
        RC58_CANDIDATE['members_sha256'][_BUILD], _RC58_SOURCES),
    NEXT_BATTLE_CANDIDATE['head']: (
        '4fbcd34ed64665bf1a721a70ec1b4d7001a8b1a5f658a585058dcf2c96e1d25a',
        NEXT_BATTLE_CANDIDATE['members_sha256'][_BUILD], _RC58_SOURCES),
}
BLOCK_SIZE = 1024 * 1024
FREE_RESERVE = 20 * 1024**3
GROUP_PLUGINS = {
    'A': ('web_bridge.dll', 'BetterBattle.dll'),
    'B': ('web_bridge.dll', 'BetterBattle.dll', 'damage_meter.dll'),
}
FRAMEWORK_RUN_FILES = {
    'BetterBattle.status': 'Prior BetterBattle status snapshot',
    'battle_operations.json': 'Prior battle operation record',
    'battle_timeline.json': 'Prior battle timeline record',
    'cache/betterbattle-45320-1.dll': 'Prior process 45320 shadow DLL',
    'cache/web_bridge-45320-2.dll': 'Prior process 45320 shadow DLL',
    'cache/damage_meter-45320-3.dll': 'Prior process 45320 shadow DLL',
    'exports/damage-45320-1.csv': 'Prior process 45320 damage export',
    'logs/ArkFramework.log': 'Prior framework log',
}
OFFLINE_STATUS = {
    'execution_ready': False,
    'runtime_ready': False,
    'bootstrap_observation': 'not_executed',
    'normal_terminal': 'unverified',
}


def stream_sha256(stream):
    digest = hashlib.sha256()
    for block in iter(lambda: stream.read(BLOCK_SIZE), b''):
        digest.update(block)
    return digest.hexdigest()


def file_sha256(path):
    with path.open('rb') as stream:
        return stream_sha256(stream)


def require_digest(expected, actual, label):
    if actual != expected:
        raise ValueError(f'{label} SHA-256 mismatch: expected {expected}, got {actual}')


def read_pinned_small_file(path, expected):
    with path.open('rb') as stream:
        data = stream.read(BLOCK_SIZE + 1)
    if len(data) > BLOCK_SIZE:
        raise ValueError(f'{path.name} exceeds the input size limit')
    require_digest(expected, hashlib.sha256(data).hexdigest(), path.name)
    return data


def archive_members(archive, root):
    """Validate every member before writing, using Windows path semantics."""
    entries = {}
    spellings = {}
    for member in archive.infolist():
        directory = member.is_dir()
        name = member.filename.removesuffix('/') if directory else member.filename
        parts = name.split('/')
        mode = stat.S_IFMT(member.external_attr >> 16)
        if (member.orig_filename != member.filename or parts[0] != root
                or (len(parts) == 1 and not directory)
                or mode not in (0, stat.S_IFDIR if directory else stat.S_IFREG)
                or member.external_attr & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or any(not part or part.endswith(('.', ' ')) or re.search(r'[<>:"\\|?*\x00-\x1f]', part)
                       or PureWindowsPath(part).is_reserved() for part in parts)):
            raise ValueError(f'unsafe ZIP member: {member.orig_filename!r}')
        if name in entries:
            raise ValueError(f'duplicate ZIP member: {name!r}')
        entries[name] = member
        for length in range(1, len(parts) + 1):
            prefix = '/'.join(parts[:length])
            if spellings.setdefault(prefix.casefold(), prefix) != prefix:
                raise ValueError(f'case-conflicting ZIP member: {name!r}')

    for name in entries:
        parent, _, _ = name.rpartition('/')
        while parent:
            if parent in entries and not entries[parent].is_dir():
                raise ValueError(f'file/directory conflict in ZIP: {name!r}')
            parent, _, _ = parent.rpartition('/')
    return {name[len(root) + 1:]: member for name, member in entries.items() if name != root}


def verify_archive(stream, pin):
    stream.seek(0)
    require_digest(pin['sha256'], stream_sha256(stream), pin['archive'])
    stream.seek(0)


def extract(archive, members, destination, exclusions):
    files = {}
    destination.mkdir()
    for name, member in members.items():
        if name in exclusions:
            continue
        path = destination / name
        if member.is_dir():
            path.mkdir(parents=True, exist_ok=True)
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(member) as source, path.open('xb') as target:
            shutil.copyfileobj(source, target, BLOCK_SIZE)
        files[name] = file_sha256(path)
    return files


def verify_client(game, preflight):
    expected = preflight['local_disk_only'][preflight['selected_client_channel']]
    for check in expected['files']:
        path = game / check['file']
        if path.resolve(strict=True) != path:
            raise ValueError(f'client fingerprint must be read from the approved game tree: {path}')
    build, _ = verify_build(game)
    if not build.get('known_build') or not build.get('amd64') or build.get('source_build') != expected['source_build']:
        raise ValueError(f'client build does not match the fixed CN PC 2.8.01 build: {build}')
    if {row['file']: row['sha256'] for row in build['files']} != {
            row['file']: row['sha256'] for row in expected['files']}:
        raise ValueError('client file hashes differ from ARK-39 preflight')
    return build


def verify_members(files, pin):
    for name, expected in pin['members_sha256'].items():
        require_digest(expected, files.get(name), f'{pin["archive"]}:{name}')


def archived_probe(candidate, pin):
    """Reassemble only the pinned script bytes. Never import or execute the retained package."""
    from event_probe import assemble_probe_source

    def read(path, expected):
        if path.resolve(strict=True) != path:
            raise ValueError('redirected probe file')
        return read_pinned_small_file(path, expected)

    manifest_sha = _ARCHIVED_LAYOUTS[pin['head']][0]
    manifest = json.loads(read(candidate / 'metadata/release.json', manifest_sha))

    def read_member(path):
        return read(path, manifest['files'][path.relative_to(candidate).as_posix()])

    return assemble_probe_source('native_pc', directory=candidate / 'collector', read_file=read_member)


def package_identity(candidate, files, pin):
    collector = candidate / 'collector'
    manifest = portable_manifest(collector)
    if manifest is None or manifest.get('head') != pin['head'] or 'v' + manifest['version'] != pin['tag']:
        raise ValueError('candidate release manifest does not match the fixed head and version')
    observed = {name: digest for name, digest in files.items() if name != 'metadata/release.json'}
    if observed != manifest['files']:
        mismatch = sorted(name for name in observed.keys() | manifest['files'].keys()
                          if observed.get(name) != manifest['files'].get(name))
        raise ValueError(f'candidate release inventory mismatch: {mismatch[:10]}')
    verify_members(files, pin)
    archived = _ARCHIVED_LAYOUTS.get(pin['head'])
    if archived is None:
        binary = native_hook_binary(collector)
    else:
        require_digest(archived[0], files.get('metadata/release.json'), 'pinned release inventory')
        require_digest(archived[1], pin['members_sha256'].get(_BUILD), 'pinned component build')
        binary = _verify_portable_files(collector, archived=archived)
    component = manifest['native_pc_native_hooks']
    if (component['scope'] != 'official-pc'
            or binary.relative_to(candidate).as_posix() not in pin['members_sha256']):
        raise ValueError('candidate does not contain the fixed production ArkPie component')
    return {
        'head': manifest['head'],
        'version': manifest['version'],
        'embedded_python_version': manifest['python'],
        'binary_scope': component['scope'],
        'provider': component['provider'],
        'protocol': component['protocol'],
        'release_manifest_sha256': files['metadata/release.json'],
        'payload_sha256': {name: files[name] for name in pin['members_sha256']},
    }


def future_plan(candidate, framework, output, game, head, scene_name, stage):
    # Descriptive argv only. The dynamic arguments stay unresolved here.
    return {
        'capture_argv': [str(candidate / 'python/python.exe'), str(candidate / 'collector/app.py'),
                         '--platform', 'native_pc', '--native-game-root', str(game),
                         '--native-pc-event-backend', 'native', '--expect-head', head,
                         '--stage', stage, '--capture-seconds', '240', '--wait-battle-seconds', '600',
                         '--require-events', '--require-progress', '--output-dir', str(output),
                         '--stop-file', str(output / 'STOP')],
        'framework_loader': {
            'executable': str(framework / 'ArkFrameworkLoader.exe'),
            'pid_argument': '--pid',
            'report_argv': ['--report', str(output / 'loader.json')],
        },
        'framework_replay_command': f'replay start {scene_name}',
        'event_verification': {
            'argv_prefix': ['python', '-m', 'acceptance.verify_live_events', str(output)],
            'cwd_required_head': head,
            'session_argument': '--native-session',
        },
        'runtime_bindings_required': {
            'pid': 'Dedicated client PID matched to this capture READY.json',
            'process_birth_filetime': 'Same dedicated client creation time matched to READY.json',
            'scene_generation': 'Generation observed by the framework for this replay',
            'native_session': 'Exact current native battle scope recorded by capture',
        },
    }


def write_json(path, data):
    pending = path.with_suffix('.pending')
    with pending.open('x', encoding='utf-8', newline='\n') as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2, sort_keys=True)
        stream.write('\n')
    pending.rename(path)


def sk5_candidate(profile):
    """Only named, immutable build choices are eligible for retained SK-5 review."""
    if profile == 'rc58':
        return RC58_CANDIDATE
    if profile == NEXT_BATTLE_PROFILE:
        return NEXT_BATTLE_CANDIDATE
    raise ValueError('unknown fixed preparation profile')


def select_profile(preflight, profile):
    if profile == 'rc56':
        return preflight
    if profile not in ('rc58', NEXT_BATTLE_PROFILE):
        raise ValueError('unknown fixed preparation profile')
    # The historical pin still supplies the unchanged client triplet and
    # framework. Bind the later candidate and scenario to the reviewed report.
    path = Path(__file__).parent / 'local_runtime' / 'evidence' / RC58_EVIDENCE
    raw = path.read_bytes().replace(b'\r\n', b'\n')
    require_digest(RC58_EVIDENCE_SHA256, hashlib.sha256(raw).hexdigest(), RC58_EVIDENCE)
    evidence = json.loads(raw)
    runs = evidence['runs']
    if len(runs) != 2 or {r['variant'] for r in runs} != {'minimal', 'statistics'}:
        raise ValueError('ARK-39 comparison inputs missing')
    for row in runs:
        for label, expected in (('candidate', RC58_CANDIDATE['sha256']),
                                ('scenario', RC58_SCENE['sha256']),
                                ('framework', preflight['framework']['sha256'])):
            require_digest(expected, row[label], label)
        if row['production_head'] != RC58_CANDIDATE['head']:
            raise ValueError('candidate head mismatch')
    candidate = sk5_candidate(profile)
    return {**preflight, 'candidate': candidate, 'scene': RC58_SCENE}


def prepare(inputs, output_name=None, *, lab_root=LAB_ROOT, profile='rc56'):
    lab_root = lab_root.absolute()
    if lab_root.resolve(strict=True) != lab_root:
        raise ValueError('approved lab root must not be redirected')
    if output_name is not None:
        if re.fullmatch(r'ark41-prepare-[a-zA-Z0-9-]{1,48}', output_name) is None:
            raise ValueError('output name must be a single ark41-prepare-* directory name')
        output = lab_root / output_name
        if output.exists() or output.is_symlink():
            raise FileExistsError(f'output already exists: {output}')

    preflight = json.loads(read_pinned_small_file(inputs / PREFLIGHT, PREFLIGHT_SHA256))
    read_pinned_small_file(inputs / REPRO, REPRO_SHA256)
    preflight = select_profile(preflight, profile)
    candidate_pin, framework_pin, scene_pin = (preflight[key] for key in ('candidate', 'framework', 'scene'))
    scene_name = scene_pin['file']
    scene_bytes = read_pinned_small_file(inputs / scene_name, scene_pin['sha256'])
    scene = json.loads(scene_bytes)
    game = lab_root / 'game'
    build = verify_client(game, preflight)

    with (inputs / candidate_pin['archive']).open('rb') as candidate_stream, \
            (inputs / framework_pin['archive']).open('rb') as framework_stream:
        verify_archive(candidate_stream, candidate_pin)
        verify_archive(framework_stream, framework_pin)
        with ZipFile(candidate_stream) as candidate_zip, ZipFile(framework_stream) as framework_zip:
            candidate_members = archive_members(candidate_zip, 'ArkDPS')
            framework_members = archive_members(framework_zip, 'ArkFramework')
            if scene_name.casefold() in {name.casefold() for name in framework_members}:
                raise ValueError(f'scene conflicts with a framework ZIP member: {scene_name}')
            # Allow for both groups, filesystem allocation overhead and receipt files.
            expanded = 2 * sum(member.file_size for member in
                               (*candidate_members.values(), *framework_members.values()))
            if shutil.disk_usage(lab_root).free < FREE_RESERVE + expanded + 128 * BLOCK_SIZE:
                raise ValueError('insufficient free space for preparation and the 20 GiB reserve')
            if output_name is None:
                output = Path(tempfile.mkdtemp(prefix='ark41-prepare-', dir=lab_root))
            else:
                output.mkdir()
            try:
                receipt, inventory = prepare_groups(output, candidate_zip, candidate_members,
                                                    framework_zip, framework_members, preflight,
                                                    scene_bytes, scene, game, build)
                receipt['inputs']['directory'] = str(inputs.resolve())
                if profile in ('rc58', NEXT_BATTLE_PROFILE):
                    receipt['inputs']['profile'] = profile
                    receipt['inputs']['preflight']['scope'] = 'client and framework only'
                    receipt['inputs']['comparison'] = {'file': RC58_EVIDENCE,
                                                       'sha256_lf': RC58_EVIDENCE_SHA256,
                                                       'scope': ('framework and scenario identity only' if profile == NEXT_BATTLE_PROFILE
                                                                 else 'input identity only')}
                    receipt['coexistence_go'] = False
                verify_archive(candidate_stream, candidate_pin)
                verify_archive(framework_stream, framework_pin)
                inventory_path = output / 'inventory.json'
                write_json(inventory_path, inventory)
                receipt['inventory'] = {'file': inventory_path.name, 'sha256': file_sha256(inventory_path)}
                receipt['free_bytes_before_receipt'] = shutil.disk_usage(lab_root).free
                if receipt['free_bytes_before_receipt'] < FREE_RESERVE + BLOCK_SIZE:
                    raise ValueError('20 GiB free space reserve would be exhausted')
                write_json(output / 'prepare-result.json', receipt)
            except (OSError, ValueError, RuntimeError, BadZipFile) as error:
                failure_path = output / 'prepare-failure.json'
                try:
                    write_json(failure_path, {
                        **OFFLINE_STATUS, 'status': 'prepare_failed', 'error': str(error),
                    })
                except OSError as write_error:
                    raise RuntimeError(f'{error}; could not write {failure_path}: {write_error}') from error
                raise RuntimeError(f'{error}; failure receipt: {failure_path}') from error
    return output / 'prepare-result.json'


def prepare_groups(output, candidate_zip, candidate_members, framework_zip, framework_members,
                   preflight, scene_bytes, scene, game, build):
    candidate_pin, framework_pin, scene_pin = (preflight[key] for key in ('candidate', 'framework', 'scene'))
    scene_name = scene_pin['file']
    present_exclusions = FRAMEWORK_RUN_FILES.keys() & framework_members.keys()
    exclusions = {}
    for name in sorted(present_exclusions | {'plugins/damage_meter.dll'}):
        with framework_zip.open(framework_members[name]) as stream:
            exclusions[name] = {
                'sha256': stream_sha256(stream),
                'groups': ['A', 'B'] if name in present_exclusions else ['A'],
                'reason': FRAMEWORK_RUN_FILES.get(name, 'Comparison plugin belongs only to group B'),
            }

    groups, inventory = {}, {}
    for group, expected_plugins in GROUP_PLUGINS.items():
        directory = output / group
        directory.mkdir()
        candidate, framework, capture = (directory / name for name in ('ArkDPS', 'ArkFramework', 'output'))
        capture.mkdir()
        candidate_files = extract(candidate_zip, candidate_members, candidate, ())
        identity = package_identity(candidate, candidate_files, candidate_pin)
        omit = {name for name, info in exclusions.items() if group in info['groups']}
        framework_files = extract(framework_zip, framework_members, framework, omit)
        verify_members(framework_files, {
            **framework_pin, 'members_sha256': {name: digest for name, digest in
                framework_pin['members_sha256'].items() if name not in omit},
        })
        with (framework / scene_name).open('xb') as stream:
            stream.write(scene_bytes)
        framework_files[scene_name] = file_sha256(framework / scene_name)
        require_digest(scene_pin['sha256'], framework_files[scene_name], scene_name)
        plugins = sorted(path.name for path in (framework / 'plugins').iterdir())
        if plugins != sorted(expected_plugins) or any(capture.iterdir()):
            raise ValueError(f'group {group} must contain its exact plugin set and an empty output')
        groups[group] = {
            'candidate': str(candidate), 'framework': str(framework), 'output': str(capture),
            'payload': identity,
            'plugins': {name: framework_files[f'plugins/{name}'] for name in plugins},
            'output_entries': [],
            'future_commands': future_plan(candidate, framework, capture, game, identity['head'],
                                           scene_name, scene['meta']['stage_code']),
        }
        inventory[group] = {'ArkDPS': candidate_files, 'ArkFramework': framework_files}

    if (inventory['A']['ArkDPS'] != inventory['B']['ArkDPS']
            or inventory['A']['ArkFramework'] != {name: digest for name, digest in
                inventory['B']['ArkFramework'].items() if name != 'plugins/damage_meter.dll'}):
        raise ValueError('group layouts differ beyond the comparison plugin')
    return {
        **OFFLINE_STATUS,
        'status': 'prepared_only',
        'inputs': {
            'preflight': {'file': PREFLIGHT, 'sha256': PREFLIGHT_SHA256},
            'historical_repro': {'file': REPRO, 'sha256': REPRO_SHA256},
            'candidate': {key: candidate_pin[key] for key in ('archive', 'sha256', 'tag', 'head')},
            'framework': {key: framework_pin[key] for key in ('archive', 'sha256', 'tag', 'head')},
            'scene': {
                'file': scene_name, 'sha256': scene_pin['sha256'],
                'stage': scene['meta']['stage_code'], 'stage_id': scene['meta']['stage_id'],
                'seed': scene['meta']['seed'],
            },
            'client': {'root': str(game), **build},
        },
        'groups': groups,
        'framework_exclusions': exclusions,
        'manual_steps_prepared': [
            'Verify the client triplet, archives, packaged payload and frozen replay.',
            'Create independent A/B candidate and framework trees and empty output directories.',
            'Stage the replay in both framework trees and record the candidate-bound capture plans.',
        ],
        'manual_steps_pending_live_go': [
            'Use the approved isolated ARK-40 LocalArknights setup after ARK-39 records actual go.',
            'Start collection and the dedicated client; prove READY and bind the actual PID and birth.',
            'Load the matching framework, submit the replay and verify actual frames, seed and scene generation.',
            'Prove the hit, event coverage and scope, sandbox finish, reset, shutdown and A/B comparison.',
            'Verify and archive actual evidence, including failures, using the candidate-scoped verifier.',
        ],
    }, inventory


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inputs', required=True, type=Path, help='directory with the fixed ARK-39 originals')
    parser.add_argument('--profile', choices=('rc56', 'rc58', NEXT_BATTLE_PROFILE), default='rc56',
                        help='fixed inputs for file preparation only, no execution grant')
    parser.add_argument('--output-name', help='fresh ark41-prepare-* directory name; generated if omitted')
    args = parser.parse_args(argv)
    try:
        receipt = prepare(args.inputs, args.output_name, profile=args.profile)
    except (OSError, ValueError, RuntimeError, BadZipFile) as error:
        print(f'ARK-41 preparation failed: {error}', file=sys.stderr)
        return 1
    print(receipt)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
