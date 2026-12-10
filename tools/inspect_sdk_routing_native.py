"""Map v29 SDK declarations to an x64 PE using disk registration tables only."""

import argparse
from bisect import bisect_right
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess

try:
    from .inspect_lifecycle_metadata import inspect, table_rows
except ImportError:
    from inspect_lifecycle_metadata import inspect, table_rows


class DiskPe:
    def __init__(self, raw):
        self.raw = raw
        if len(raw) < 64 or raw[:2] != b'MZ':
            raise ValueError('Expected a disk PE image')
        pe = self.unpack('<I', 0x3c)[0]
        if self.bytes(pe, 4) != b'PE\0\0' or self.unpack('<H', pe + 4)[0] != 0x8664:
            raise ValueError('Expected an AMD64 PE')
        optional = pe + 24
        if self.unpack('<H', optional)[0] != 0x20b:
            raise ValueError('Expected PE32+ optional header')
        self.base = self.unpack('<Q', optional + 24)[0]
        self.sections = []
        section_start = optional + self.unpack('<H', pe + 20)[0]
        for index in range(self.unpack('<H', pe + 6)[0]):
            row = section_start + index * 40
            size, rva, disk_bytes, disk = self.unpack('<4I', row + 8)
            self.bytes(disk, disk_bytes)
            self.sections.append({'name': self.bytes(row, 8).rstrip(b'\0').decode('ascii'),
                                  'rva': rva, 'virtual_bytes': size, 'disk': disk, 'bytes': disk_bytes,
                                  'executable': bool(self.unpack('<I', row + 36)[0] & 0x20000000)})
        exception_rva, exception_bytes = self.unpack('<2I', optional + 112 + 3 * 8)
        if exception_bytes % 12:
            raise ValueError('Invalid AMD64 exception directory')
        exception = self.offset(self.base + exception_rva, exception_bytes)
        rows = [self.unpack('<3I', exception + index) for index in range(0, exception_bytes, 12)]
        self.unwind = {row[0]: row[2] for row in rows}
        self.functions = [row[:2] for row in rows]
        if self.functions != sorted(self.functions) or len(self.unwind) != len(rows):
            raise ValueError('Unsorted or duplicate AMD64 exception directory')
        if any(first >= last or not self.executable(self.base + first)
               or not self.executable(self.base + last - 1) for first, last in self.functions):
            raise ValueError('AMD64 function extent outside executable sections')
        self.starts = [entry[0] for entry in self.functions]
        self.parents = {}
        self.fragments = None

    def bytes(self, offset, size):
        if offset < 0 or size < 0 or offset + size > len(self.raw):
            raise ValueError('Read outside PE file')
        return self.raw[offset:offset + size]

    def unpack(self, fmt, offset):
        self.bytes(offset, struct.calcsize(fmt))
        return struct.unpack_from(fmt, self.raw, offset)

    def offset(self, va, size=1):
        for section in self.sections:
            relative = va - self.base - section['rva']
            if 0 <= relative and relative + size <= section['bytes']:
                return section['disk'] + relative
        raise ValueError(f'Address outside disk-backed PE sections: {va:#x}')

    def address(self, offset):
        for section in self.sections:
            relative = offset - section['disk']
            if 0 <= relative < section['bytes']:
                return self.base + section['rva'] + relative
        raise ValueError('File offset outside PE sections')

    def executable(self, va):
        return any(section['executable'] and self.base + section['rva'] <= va
                   < self.base + section['rva'] + section['bytes'] for section in self.sections)

    def find(self, needle):
        # Registration records and module strings are data. Code bytes are not candidates.
        for section in self.sections:
            if section['executable']:
                continue
            end = section['disk'] + section['bytes']
            at = self.raw.find(needle, section['disk'], end)
            while at >= 0:
                yield at
                at = self.raw.find(needle, at + 1, end)

    def function(self, rva):
        index = bisect_right(self.starts, rva) - 1
        if index >= 0 and self.functions[index][0] <= rva < self.functions[index][1]:
            return self.functions[index]
        return None

    def unwind_parent(self, rva):
        index = bisect_right(self.starts, rva) - 1
        if index < 0 or not self.functions[index][0] <= rva < self.functions[index][1]:
            return None
        # UNW_FLAG_CHAININFO connects split code ranges to their primary runtime function.
        begin = self.functions[index][0]
        if begin in self.parents:
            return self.parents[begin]
        seen = set()
        while begin not in seen:
            seen.add(begin)
            at = self.offset(self.base + self.unwind[begin], 4)
            flags, _, slots, _ = self.unpack('<4B', at)
            if not (flags >> 3 & 4):
                self.parents.update({part: begin for part in seen})
                return begin
            primary = self.unpack('<3I', at + 4 + ((slots + 1) // 2) * 4)
            begin = primary[0]
            if begin not in self.unwind:
                raise ValueError('Chained unwind target missing from runtime functions')
        raise ValueError('Cyclic chained unwind information')

    def function_fragments(self, rva):
        primary = self.unwind_parent(rva)
        if primary is None:
            return []
        if self.fragments is None:
            self.fragments = defaultdict(list)
            for begin, end in self.functions:
                self.fragments[self.unwind_parent(begin)].append((begin, end))
        return self.fragments[primary]


class NativeMetadata:
    def __init__(self, raw, pe):
        self.raw, self.pe = raw, pe
        self.header = struct.unpack_from('<80I', raw)
        self.types = [struct.unpack_from('<17i8H2I', raw, self.header[40] + index)
                      for index in range(0, self.header[41], 92)]
        self.byval = {row[2]: index for index, row in enumerate(self.types)}
        if self.header[43] % 40 or self.header[42] + self.header[43] > len(raw):
            raise ValueError('Invalid image table')
        self.images = {}
        self.owner_images = {}
        for at in range(self.header[42], self.header[42] + self.header[43], 40):
            row = struct.unpack_from('<10i', raw, at)
            image = self.text(row[0])
            indices = table_rows(row[2], row[3], self.header[41], 92)
            self.images[image] = list(indices)
            self.owner_images.update({index: image for index in indices})
        self.modules, self.methods, self.symbols = {}, {}, defaultdict(list)
        self.registration = self.metadata_registration()

    def text(self, index):
        if not 0 <= index < self.header[7]:
            raise ValueError('Invalid metadata string index')
        start = self.header[6] + index
        return self.raw[start:self.raw.index(0, start, self.header[6] + self.header[7])].decode('utf-8')

    def type_name(self, index):
        row = self.types[index]
        if row[3] in self.byval:
            return self.type_name(self.byval[row[3]]) + '.' + self.text(row[0])
        return '.'.join(part for part in (self.text(row[1]), self.text(row[0])) if part)

    def metadata_registration(self):
        candidates = []
        count = len(self.types)
        for at in self.pe.find(struct.pack('<Q', count)):
            if at < 80:
                continue
            try:
                if self.pe.unpack('<Q', at + 16)[0] != count:
                    continue
                row = self.pe.unpack('<16Q', at - 80)
                if row[6] <= max(self.byval) or row[6] > 1000000:
                    continue
                self.pe.offset(row[7], row[6] * 8)
                self.pe.offset(row[11], count * 8)
                self.pe.offset(row[13], count * 8)
                # Counts alone can collide with adjacent generic tables, especially
                # in small fixtures. Verify declared by-value type identities too.
                for type_index in {0, count // 2, count - 1}:
                    byval = self.types[type_index][2]
                    pointer = self.pe.unpack('<Q', self.pe.offset(row[7] + byval * 8, 8))[0]
                    data, bits = self.pe.unpack('<QI', self.pe.offset(pointer, 12))
                    if data != type_index or (bits >> 16 & 0xff) not in (0x11, 0x12):
                        raise ValueError('Registration type identity mismatch')
                candidates.append((self.pe.address(at - 80), row))
            except ValueError:
                continue
        if len(candidates) != 1:
            raise ValueError(f'Expected one verified metadata registration, found {len(candidates)}')
        return candidates[0]

    def label(self, rva):
        symbols = self.symbols.get(rva, [])
        return {'methods': [row['name'] for row in symbols[:8]], 'alias_count': len(symbols)}

    def native_type(self, index):
        values = self.registration[1]
        if not 0 <= index < values[6]:
            raise ValueError('Type index outside native registration')
        pointer = self.pe.unpack('<Q', self.pe.offset(values[7] + index * 8, 8))[0]
        return self.pe.unpack('<QI', self.pe.offset(pointer, 12))

    def type_label(self, index):
        data, bits = self.native_type(index)
        kind = bits >> 16 & 0xff
        primitives = {1: 'Void', 2: 'Boolean', 3: 'Char', 4: 'SByte', 5: 'Byte',
                      6: 'Int16', 7: 'UInt16', 8: 'Int32', 9: 'UInt32', 10: 'Int64',
                      11: 'UInt64', 12: 'Single', 13: 'Double', 14: 'String',
                      24: 'IntPtr', 25: 'UIntPtr', 28: 'Object'}
        if kind in primitives:
            return 'System.' + primitives[kind]
        if kind in (0x11, 0x12) and data < len(self.types):
            return self.type_name(data)
        return f'type-index:{index}'

    def generic_methods(self, definition_indices):
        candidates = []
        count = len(self.images)
        for at in self.pe.find(struct.pack('<Q', count)):
            if at < 13 * 8:
                continue
            try:
                pointer = self.pe.unpack('<Q', at + 8)[0]
                modules = self.pe.unpack(f'<{count}Q', self.pe.offset(pointer, count * 8))
                names = set()
                for module in modules:
                    name_pointer = self.pe.unpack('<Q', self.pe.offset(module, 8))[0]
                    position = self.pe.offset(name_pointer)
                    end = self.pe.raw.index(0, position, position + 256)
                    names.add(self.pe.raw[position:end].decode('ascii'))
                row = self.pe.unpack('<15Q', at - 13 * 8)
                if names == self.images.keys() and 0 < row[2] < 1000000:
                    self.pe.offset(row[3], row[2] * 8)
                    candidates.append((self.pe.address(at - 13 * 8), row))
            except (ValueError, UnicodeDecodeError):
                continue
        if len(candidates) != 1:
            raise ValueError(f'Expected one v29 code registration, found {len(candidates)}')
        code_address, code = candidates[0]
        registration = self.registration[1]
        spec_offset = self.pe.offset(registration[9], registration[8] * 12)
        specs = {index: row for index in range(registration[8])
                 if (row := self.pe.unpack('<3i', spec_offset + index * 12))[0] in definition_indices}
        table_offset = self.pe.offset(registration[5], registration[4] * 16)
        methods = []
        for row in struct.iter_unpack('<4i', self.pe.bytes(table_offset, registration[4] * 16)):
            if row[0] not in specs:
                continue
            definition, class_inst, method_inst = specs[row[0]]
            if not 0 <= row[1] < code[2]:
                raise ValueError('Generic method pointer index outside code registration')
            pointer = self.pe.unpack('<Q', self.pe.offset(code[3] + row[1] * 8, 8))[0]
            if not self.pe.executable(pointer):
                raise ValueError('Generic method pointer is not executable')
            entry = {**self.methods[definition], 'method_spec_index': row[0],
                     'generic_pointer_index': row[1], 'native_rva': pointer - self.pe.base,
                     'class_instantiation_index': class_inst, 'method_instantiation_index': method_inst}
            methods.append(entry)
            self.symbols[entry['native_rva']].append(entry)
        return code_address, methods

    def module(self, image):
        if image in self.modules:
            return self.modules[image]
        count = sum(self.types[index][17] for index in self.images[image])
        candidates = []
        for name_offset in self.pe.find(image.encode('utf-8') + b'\0'):
            for at in self.pe.find(struct.pack('<Q', self.pe.address(name_offset))):
                va = self.pe.address(at)
                if va % 8:
                    continue
                _, observed_count, table = self.pe.unpack('<3Q', at)
                if observed_count != count or not count:
                    continue
                try:
                    pointers = self.pe.unpack(f'<{count}Q', self.pe.offset(table, count * 8))
                except ValueError:
                    continue
                if all(value == 0 or self.pe.executable(value) for value in pointers):
                    candidates.append({'rva': va - self.pe.base, 'table_rva': table - self.pe.base,
                                       'pointers': pointers})
        if len(candidates) != 1:
            raise ValueError(f'Expected one verified code module for {image}, found {len(candidates)}')
        self.modules[image] = candidates[0]
        for index in self.images[image]:
            row = self.types[index]
            for method_index in table_rows(row[9], row[17], self.header[13], 32):
                method = self.describe_method(method_index)
                self.methods[method_index] = method
                if method['native_rva'] is not None:
                    self.symbols[method['native_rva']].append(method)
        return candidates[0]

    def describe_method(self, index):
        row = struct.unpack_from('<6i4H', self.raw, self.header[12] + index * 32)
        image = self.owner_images[row[1]]
        module = self.modules[image]
        token = row[5] & 0xffffffff
        slot = (token & 0xffffff) - 1
        if token >> 24 != 6 or not 0 <= slot < len(module['pointers']):
            raise ValueError('Invalid per-module method token')
        pointer = module['pointers'][slot]
        parameters = []
        for parameter_index in table_rows(row[3], row[-1], self.header[23], 12):
            parameter = struct.unpack_from('<3i', self.raw, self.header[22] + parameter_index * 12)
            parameters.append({'name': self.text(parameter[0]), 'type_index': parameter[2],
                               'type': self.type_label(parameter[2])})
        return {'name': self.type_name(row[1]) + '.' + self.text(row[0]), 'image': image,
                'method_definition_index': index, 'token': token, 'flags': row[6], 'slot': row[8],
                'implementation_flags': row[7], 'static': bool(row[6] & 0x10),
                'pinvoke': bool(row[6] & 0x2000), 'return_type': self.type_label(row[2]),
                'return_type_index': row[2], 'parameters': parameters,
                'generic_container_index': row[4], 'native_rva': pointer - self.pe.base if pointer else None}

    def fields(self, index):
        row = self.types[index]
        values = self.registration[1]
        pointer = self.pe.unpack('<Q', self.pe.offset(values[11] + index * 8, 8))[0]
        if row[19] and not pointer:
            raise ValueError('Missing native field offset table')
        offsets = self.pe.unpack(f'<{row[19]}i', self.pe.offset(pointer, row[19] * 4)) if row[19] else []
        result = []
        for relative, field_index in enumerate(table_rows(row[8], row[19], self.header[25], 12)):
            field = struct.unpack_from('<3i', self.raw, self.header[24] + field_index * 12)
            _, bits = self.native_type(field[1])
            result.append({'name': self.text(field[0]), 'type_index': field[1], 'attributes': bits & 0xffff,
                           'offset': offsets[relative], 'type': self.type_label(field[1]),
                           'static': bool(bits & 0x10),
                           'value_type_object_header_included': bool(row[25] & 1)})
        return result

    def reference(self, va):
        try:
            at = self.pe.offset(va, 8)
            value = self.pe.unpack('<Q', at)[0]
        except ValueError:
            return None
        if value & 1 and value <= 0xffffffff:
            kind, index = value >> 29, (value & 0x1fffffff) >> 1
            if kind in (1, 2) and index < self.registration[1][6]:
                data, bits = self.native_type(index)
                native_kind = bits >> 16 & 0xff
                name = self.type_name(data) if native_kind in (0x11, 0x12) and data < len(self.types) else None
                return {'kind': 'type', 'type_index': index, 'name': name}
            if kind == 3 and index < self.header[13] // 32:
                row = struct.unpack_from('<6i4H', self.raw, self.header[12] + index * 32)
                return {'kind': 'method', 'method_definition_index': index,
                        'name': self.type_name(row[1]) + '.' + self.text(row[0])}
            if kind == 6 and index < self.registration[1][8]:
                spec = self.pe.unpack('<3i', self.pe.offset(self.registration[1][9] + index * 12, 12))
                if not 0 <= spec[0] < self.header[13] // 32:
                    raise ValueError('Generic method definition outside metadata table')
                row = struct.unpack_from('<6i4H', self.raw, self.header[12] + spec[0] * 32)
                return {'kind': 'generic_method', 'method_spec_index': index,
                        'method_definition_index': spec[0],
                        'name': self.type_name(row[1]) + '.' + self.text(row[0])}
            if kind == 5 and index < self.header[3] // 8:
                size, start = struct.unpack_from('<2I', self.raw, self.header[2] + index * 8)
                if start + size > self.header[5]:
                    raise ValueError('Literal outside metadata string data')
                literal = self.raw[self.header[4] + start:self.header[4] + start + size]
                return {'kind': 'string_literal', 'index': index, 'bytes': size,
                        'sha256': hashlib.sha256(literal).hexdigest()}
        end = self.pe.raw.find(b'\0', at, at + 96)
        native_name = self.pe.raw[at:end].decode('ascii', errors='replace') if end >= 0 else ''
        if re.fullmatch(r'(?:HGU8SDK|HgSdk)[A-Za-z0-9_]+', native_name):
            return {'kind': 'native_export_name', 'name': native_name}
        return None


def disassemble(pe, metadata, image, objdump, rva):
    ranges = pe.function_fragments(rva)
    if not ranges:
        next_method = min((value for value in metadata.symbols if value > rva), default=rva + 64)
        ranges = [(rva, min(rva + 64, next_method))]
    begin, end = min(part[0] for part in ranges), max(part[1] for part in ranges)
    if sum(last - first for first, last in ranges) > 128 * 1024 or not begin <= rva < end:
        raise ValueError('Unexpected disassembly extent')
    output = '\n'.join(subprocess.check_output(
        [str(objdump), '--disassemble', '--x86-asm-syntax=intel',
         f'--start-address={pe.base + first:#x}', f'--stop-address={pe.base + last:#x}', str(image)],
        text=True, encoding='utf-8', timeout=20) for first, last in ranges)
    instructions = []
    for line in output.splitlines():
        match = re.match(r'^([0-9a-f]+):\s+(?:[0-9a-f]{2}\s+)+\s*([a-z].*)$', line)
        if not match:
            continue
        va, instruction = int(match[1], 16), ' '.join(match[2].split())
        if not any(first <= va - pe.base < last for first, last in ranges):
            continue
        entry = {'rva': va - pe.base, 'instruction': instruction}
        call = re.match(r'(?:call|jmp) (0x[0-9a-f]+)', instruction)
        if call:
            target = int(call[1], 16) - pe.base
            entry['direct_target_rva'] = target
            entry['target'] = metadata.label(target)
        reference = re.search(r'# (0x[0-9a-f]+)', instruction)
        if reference:
            target = int(reference[1], 16)
            if item := metadata.reference(target):
                entry['reference'] = item
        instructions.append(entry)
        if pe.function(rva) is None and (instruction == 'ret' or instruction.startswith('jmp ')):
            break
    if not instructions:
        raise ValueError('No disassembly instructions parsed')
    return {'begin_rva': begin, 'end_rva': end, 'ranges': ranges,
            'extent': 'unwind' if pe.function(rva) else 'bounded_prefix',
            'instructions': instructions}


def callers(pe, metadata, image_path, objdump, targets, disassemblies):
    candidates = defaultdict(list)
    for section in pe.sections:
        if not section['executable']:
            continue
        code = pe.bytes(section['disk'], section['bytes'])
        for match in re.finditer(b'[\xe8\xe9]', code):
            at = match.start()
            if at + 5 > len(code):
                continue
            rva = section['rva'] + at
            target = rva + 5 + struct.unpack_from('<i', code, at + 1)[0]
            if target in targets and (bounds := pe.function(rva)):
                candidates[bounds[0]].append((rva, target))
    if len(candidates) > 128:
        raise ValueError('Too many caller candidates for a bounded SDK analysis')
    verified = []
    for begin, edges in sorted(candidates.items()):
        if begin not in disassemblies:
            disassemblies[begin] = disassemble(pe, metadata, image_path, objdump, begin)
        instructions = {row['rva']: row for row in disassemblies[begin]['instructions']}
        for site, target in edges:
            instruction = instructions.get(site, {})
            if instruction.get('direct_target_rva') == target:
                verified.append({'caller_rva': begin, 'site_rva': site, 'target_rva': target,
                                 'primary_rva': pe.unwind_parent(begin),
                                 'caller': metadata.label(begin), 'target': metadata.label(target)})
    return verified


def analyze(metadata_path, image_path, metadata_sha256, image_sha256, objdump):
    declarations = inspect(metadata_path, profile='sdk-routing', expected_sha256=metadata_sha256)
    raw = image_path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != image_sha256.lower():
        raise ValueError('Native image SHA-256 mismatch')
    pe = DiskPe(raw)
    metadata_raw = metadata_path.read_bytes()
    if hashlib.sha256(metadata_raw).hexdigest() != declarations['metadata_sha256']:
        raise ValueError('Metadata changed during analysis')
    metadata = NativeMetadata(metadata_raw, pe)
    images = {metadata.owner_images[row['type_definition_index']] for row in declarations['types'].values()}
    for image in sorted(images):
        metadata.module(image)
    # The game entry and SDK bootstrap callers are compiled into separate managed images.
    for image in ('Assembly-CSharp.dll', 'mscorlib.dll'):
        if image in metadata.images and image not in metadata.modules:
            metadata.module(image)
    generic_indices = {row['method_definition_index'] for row in metadata.methods.values()
                       if row['name'] in {'U8.SDK.U8SDKInterface.PublicInit', 'U8.SDK.U8SDKInterface.V2PublicInit'}
                       or (row['name'].startswith('U8.SDK.U8SDKInterface.')
                           and ('<V2PublicInit>' in row['name'] or '<PublicInit>' in row['name']))}
    code_registration, generic_methods = metadata.generic_methods(generic_indices)
    targets = set()
    for row in declarations['types'].values():
        for method in row['methods']:
            mapped = metadata.methods[method['method_definition_index']]
            method.update(mapped)
            if mapped['native_rva'] is not None:
                targets.add(mapped['native_rva'])
        row['native_fields'] = metadata.fields(row['type_definition_index'])
    targets.update(method['native_rva'] for method in generic_methods)
    disassemblies = {rva: disassemble(pe, metadata, image_path, objdump, rva) for rva in sorted(targets)}
    caller_targets = {row['native_rva'] for row in metadata.methods.values()
                      if row['name'] in {
                          'U8.SDK.U8SDKInterface.PublicLoadExtraConfig',
                          'Torappu.Config.U8Config.ConfirmExtraConfig',
                          'U8.SDK.SDKInterfaceWIN.LoadExtraConfig', 'U8.SDK.SDKInterfaceWIN.V2Init',
                          'Torappu.SDK.U8ExternalTools.InitSystemsWithExtConfig',
                      } and row['native_rva'] is not None}
    caller_targets.update(method['native_rva'] for method in generic_methods
                          if method['name'] in {'U8.SDK.U8SDKInterface.PublicInit', 'U8.SDK.U8SDKInterface.V2PublicInit'})
    direct_callers = callers(pe, metadata, image_path, objdump, caller_targets, disassemblies)
    related = {method['native_rva'] for method in metadata.methods.values() if method['name'] in {
        'Torappu.SDK.U8ExternalTools._HandleInitExtConfigs',
        'Torappu.Network.NetworkOptions..ctor',
        'Torappu.Network.NetworkOptions._FindActiveRouter',
        'Torappu.Config.U8Config.IsGameUpdateV2Enabled', 'Torappu.Config.U8Config.ShouldUseGameUpdate',
        'Torappu.Config.GetLatestGameRequest.MakeRequestUrl',
        'U8.SDK.SDKInterfaceWIN.DataActionCallback', 'U8.SDK.SDKInterfaceWIN.ASyncDataActionCallback',
        'U8.SDK.SDKInterfaceWIN..ctor',
        'Torappu.Network.Networker.OverrideNetworkOptions', 'Torappu.Network.Networker.OverrideNetworkRouterUrl',
        'Torappu.Config.U8Config.InitExtConfig.NetworkOptions.ToNetworkConfig',
        'U8.SDK.U8SDKInterface.PublicLogin','U8.SDK.U8SDKInterface.PublicAuth',
        'U8.SDK.U8SDKInterface.<>c__DisplayClass55_1.<PublicAuth>b__1',
        'U8.SDK.U8SDKInterface.<>c__DisplayClass55_2.<PublicAuth>b__3',
        'U8.SDK.SDKExternalToolsShortcut._AuthUrl','U8.SDK.SDKExternalToolsShortcut.U8AuthResponse.LoadFromJSON',
        'Torappu.UI.HotUpdate.HotUpdateViewController.OnPanelFinishClick',
        'Torappu.UI.HotUpdate.HotUpdateViewController.ReadyToLoginNode.Work',
        'Torappu.UI.Login.LoginViewController.StartMainLoginProcess',
        'Torappu.UI.Login.LoginViewController._LoginServiceSuccess',
        'Torappu.UI.Login.LoginViewController._SyncDataServiceSuccess',
        'Torappu.UI.Login.LoginViewController.<>c__DisplayClass57_0.<_SDKLoginImpl>b__0',
    } and method['native_rva'] is not None}
    related.update(edge['primary_rva'] for edge in direct_callers if edge['primary_rva'] is not None)
    for body in list(disassemblies.values()):
        for instruction in body['instructions']:
            reference = instruction.get('reference', {})
            if reference.get('kind') == 'method':
                method = metadata.methods.get(reference['method_definition_index'])
                if method and method['native_rva'] is not None:
                    related.add(method['native_rva'])
            target = instruction.get('direct_target_rva')
            names = metadata.symbols.get(target, [])
            if any(row['name'].startswith(('U8.SDK.SDKInterfaceWIN.', 'Torappu.Network.NetworkOptions.'))
                   for row in names):
                related.add(target)
    for rva in sorted(related - disassemblies.keys()):
        disassemblies[rva] = disassemble(pe, metadata, image_path, objdump, rva)
    related_types = {}
    for index in range(len(metadata.types)):
        name = metadata.type_name(index)
        if name in {'Torappu.SDK.U8ExternalTools', 'Torappu.Network.Networker',
                    'Torappu.Network.Networker.Configuration', 'Torappu.Config.GetLatestGameRequest',
                    'U8.SDK.SDKInterfaceWIN.<>c__DisplayClass35_0',
                    'Torappu.SDK.HGLatestGameInfo','Torappu.SDK.HGGameUpdateInterface',
                    'Torappu.UI.HotUpdate.GameUpdateSDK.Callback','Torappu.UI.HotUpdate.GameUpdateUtils',
                    'U8.SDK.U8LoginResult','U8.SDK.U8SDKInterface.AuthStatus','U8.SDK.SDKExternalToolsShortcut.U8AuthResponse',
                    'Torappu.LoginResponse','Torappu.SyncDataResponse','Torappu.UI.Login.LoginViewController',
                    'Torappu.UI.HotUpdate.HotUpdateViewController','Torappu.UI.HotUpdate.HotUpdateViewController.ReadyToLoginNode'}:
            definition = metadata.types[index]
            related_types[name] = {
                'type_definition_index': index, 'native_fields': metadata.fields(index),
                'methods': [metadata.methods[method_index] for method_index in
                            table_rows(definition[9], definition[17], metadata.header[13], 32)]}
    owner_methods = {}
    for name, row in declarations['types'].items():
        definition = metadata.types[row['type_definition_index']]
        owner_methods[name] = [metadata.methods[index] for index in
                               table_rows(definition[9], definition[17], metadata.header[13], 32)]
    declarations.update(native_image_sha256=image_sha256.lower(), image_base=pe.base,
                        metadata_registration_rva=metadata.registration[0] - pe.base,
                        code_registration_rva=code_registration - pe.base,
                        generic_methods=generic_methods,
                        code_modules={name: {'rva': row['rva'], 'table_rva': row['table_rva'],
                                             'method_count': len(row['pointers'])} for name, row in metadata.modules.items()},
                        direct_callers=direct_callers,
                        owner_methods=owner_methods,
                        symbols={rva: metadata.label(rva) for rva in disassemblies},
                        disassemblies=disassemblies, related_types=related_types,
                        objdump_sha256=hashlib.sha256(objdump.read_bytes()).hexdigest(),
                        tool_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                        source='Disk v29 registration tables and bounded AMD64 disassembly; runtime unverified',
                        runtime_ready=False)
    return declarations


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('metadata', type=Path)
    parser.add_argument('gameassembly', type=Path)
    parser.add_argument('--metadata-sha256', required=True)
    parser.add_argument('--native-sha256', required=True)
    parser.add_argument('--objdump', type=Path, required=True, help='LLVM objdump executable')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = analyze(args.metadata, args.gameassembly, args.metadata_sha256, args.native_sha256, args.objdump)
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(result, stream, indent=2)
        stream.write('\n')


if __name__ == '__main__':
    main()
