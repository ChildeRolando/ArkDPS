"""Inspect pinned SDK PE exports and configuration-name references without loading them."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess

try:
    from .inspect_sdk_routing_native import DiskPe
except ImportError:
    from inspect_sdk_routing_native import DiskPe


EXPORTS = {
    'U8SDK.dll': {'HGU8SDKLoadExtraConfig', 'HGU8SDKV2Init', 'HGU8SDKPreInit',
                  'HGU8SDKInitLibrary', 'HGU8SDKInitDatacallback'},
    'hgsdk.dll': {'HgSdkSetupSDKConfig', 'HgSdkSetExtraConfig', 'HgSdkInit'},
}
CONFIG_NAMES = ('u8ExtraConfig.bin', 'config.bin', 'config.gryph',
                'sdk_hgsdk_config.bin', 'sdk_hgsdk_config.gryph')


def cstring(pe, rva):
    at = pe.offset(pe.base + rva)
    end = pe.raw.find(b'\0', at, min(len(pe.raw), at + 512))
    if end < 0:
        raise ValueError('Unterminated PE name')
    return pe.raw[at:end].decode('ascii')


def exports(pe):
    optional = pe.unpack('<I', 0x3c)[0] + 24
    rva, size = pe.unpack('<2I', optional + 112)
    at = pe.offset(pe.base + rva, 40)
    row = pe.unpack('<IIHH7I', at)
    count, names = row[6:8]
    functions = pe.unpack(f'<{count}I', pe.offset(pe.base + row[8], count * 4))
    name_table = pe.unpack(f'<{names}I', pe.offset(pe.base + row[9], names * 4))
    ordinals = pe.unpack(f'<{names}H', pe.offset(pe.base + row[10], names * 2))
    result = {}
    for name_rva, ordinal in zip(name_table, ordinals):
        if ordinal >= count:
            raise ValueError('Export ordinal outside function table')
        target = functions[ordinal]
        result[cstring(pe, name_rva)] = {'rva': target, 'forwarded': rva <= target < rva + size}
    return result


def config_strings(pe):
    for name in CONFIG_NAMES:
        for encoding in ('ascii', 'utf-16-le'):
            needle = name.encode(encoding)
            for at in pe.find(needle):
                start = at
                # Match the known relative path prefix, rather than walking into
                # neighboring data that happens to look like ASCII wide chars.
                prefix = '/U8Data/config/'.encode(encoding)
                if at >= len(prefix) and pe.raw[at - len(prefix):at] == prefix:
                    start -= len(prefix)
                else:
                    unit = 2 if encoding == 'utf-16-le' else 1
                    previous = pe.raw[max(0, at - unit):at].decode(encoding, errors='replace')
                    if name in ('config.bin', 'config.gryph') and re.fullmatch(r'[A-Za-z0-9_]', previous):
                        continue  # A basename embedded in another filename.
                yield {'name': name, 'encoding': encoding, 'rva': pe.address(start) - pe.base,
                       'literal_path': pe.raw[start:at + len(needle)].decode(encoding)}


def analyze(path, expected_sha256, objdump, extra_rvas=()):
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != expected_sha256.lower():
        raise ValueError('SDK SHA-256 mismatch')
    if path.name not in EXPORTS:
        raise ValueError('Only the fixed SDK module names are supported')
    pe = DiskPe(raw)
    selected = {name: row for name, row in exports(pe).items() if name in EXPORTS[path.name]}
    if selected.keys() != EXPORTS[path.name] or any(
            row['forwarded'] or not pe.executable(pe.base + row['rva']) for row in selected.values()):
        raise ValueError('Expected direct SDK named exports')
    # SDK images are small. Decode once to find instruction-aligned RIP references;
    # source configuration contents and arbitrary native strings are never dumped.
    text = subprocess.check_output([str(objdump), '--disassemble', '--x86-asm-syntax=intel', str(path)],
                                   text=True, encoding='utf-8', timeout=30)
    instructions = []
    for line in text.splitlines():
        match = re.match(r'^([0-9a-f]+):\s+(?:[0-9a-f]{2}\s+)+\s*([a-z].*)$', line)
        if match:
            instructions.append((int(match[1], 16) - pe.base, ' '.join(match[2].split())))
    config_references = []
    for reference in config_strings(pe):
        va = pe.base + reference['rva']
        uses = []
        for rva, instruction in instructions:
            target = re.search(r'# (0x[0-9a-f]+)', instruction)
            if target and int(target[1], 16) == va:
                uses.append({'site_rva': rva, 'function_rva': pe.unwind_parent(rva),
                             'instruction': instruction})
        config_references.append({**reference, 'uses': uses})
    functions = {}
    for name, row in selected.items():
        target = row['rva']
        ranges = pe.function_fragments(target)
        if not ranges:
            raise ValueError('SDK export has no AMD64 unwind extent')
        functions[name] = {**row, 'ranges': ranges, 'instructions': [
            {'rva': rva, 'instruction': instruction} for rva, instruction in instructions
            if any(first <= rva < last for first, last in ranges)]}
    referenced_functions = {}
    if len(extra_rvas) > 16:
        raise ValueError('At most sixteen explicit native function roots are allowed')
    for function in extra_rvas:
        if pe.function(function) is None or pe.function(function)[0] != function:
            raise ValueError('Explicit root must start at a disk AMD64 runtime function')
        ranges = pe.function_fragments(function)
        referenced_functions[function] = {'ranges': ranges, 'instructions': [
            {'rva': rva, 'instruction': instruction} for rva, instruction in instructions
            if any(first <= rva < last for first, last in ranges)]}
    for reference in config_references:
        for use in reference['uses']:
            function = use['function_rva']
            if function is not None and function not in referenced_functions:
                ranges = pe.function_fragments(function)
                referenced_functions[function] = {'ranges': ranges, 'instructions': [
                    {'rva': rva, 'instruction': instruction} for rva, instruction in instructions
                    if any(first <= rva < last for first, last in ranges)]}
    wanted = {row['rva'] for row in selected.values()} | set(referenced_functions)
    direct_callers = []
    for rva, instruction in instructions:
        call = re.match(r'(?:call|jmp) (0x[0-9a-f]+)', instruction)
        if call:
            target = int(call[1], 16) - pe.base
            if target in wanted:
                primary = pe.unwind_parent(rva)
                direct_callers.append({'site_rva': rva, 'target_rva': target, 'primary_rva': primary})
                if primary is not None and primary not in referenced_functions:
                    ranges = pe.function_fragments(primary)
                    referenced_functions[primary] = {'ranges': ranges, 'instructions': [
                        {'rva': site, 'instruction': op} for site, op in instructions
                        if any(first <= site < last for first, last in ranges)]}
    return {'module': path.name, 'sha256': digest, 'bytes': len(raw), 'image_base': pe.base,
            'exports': functions, 'config_name_references': config_references,
            'referenced_functions': referenced_functions, 'direct_callers': direct_callers,
            'objdump_sha256': hashlib.sha256(objdump.read_bytes()).hexdigest(),
            'tool_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            'explicit_function_roots': extra_rvas,
            'source': 'Disk export table and AMD64 disassembly only; no SDK API was called',
            'runtime_ready': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sdk', type=Path)
    parser.add_argument('--sha256', required=True)
    parser.add_argument('--objdump', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--function-rva', action='append', type=lambda value: int(value, 0), default=[])
    args = parser.parse_args()
    result = analyze(args.sdk, args.sha256, args.objdump, args.function_rva)
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(result, stream, indent=2)
        stream.write('\n')


if __name__ == '__main__':
    main()
