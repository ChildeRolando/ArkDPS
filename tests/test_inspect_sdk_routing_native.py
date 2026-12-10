import struct

import pytest

from native_pc.inspect_sdk_routing_native import DiskPe, NativeMetadata
from native_pc.inspect_sdk_pe import analyze as inspect_sdk_pe, config_strings, exports


@pytest.fixture
def disk_registration():
    strings = bytearray(b'\0')

    def text(value):
        index = len(strings)
        strings.extend(value.encode() + b'\0')
        return index

    type_name, namespace, image_name = text('SDK'), text('Fixture'), text('Fixture.dll')
    field_name, first, second = text('field'), text('First'), text('Second')
    definition = struct.pack('<17i8H2I', type_name, namespace, 0, -1, 0, 0, -1, 0,
                             0, 0, -1, -1, -1, -1, -1, -1, -1,
                             2, 0, 1, 0, 0, 0, 0, 0, 0, 0x02000001)
    # The module slot comes from the token, not the global definition index.
    methods = (struct.pack('<6i4H', first, 0, 1, -1, -1, 0x06000002, 0x16, 0, 0, 0)
               + struct.pack('<6i4H', second, 0, 1, -1, -1, 0x06000001, 0x16, 0, 0, 0))
    fields = struct.pack('<3i', field_name, 1, 0x04000001)
    images = struct.pack('<10i', image_name, 0, 0, 1, -1, 0, -1, 0x20000001, 0, 0)
    header, tables = [0xFAB11BAF, 29] + [0] * 78, bytearray()
    for column, contents in ((6, strings), (12, methods), (24, fields), (40, definition), (42, images)):
        header[column:column + 2] = 320 + len(tables), len(contents)
        tables.extend(contents)
    metadata = struct.pack('<80I', *header) + tables

    raw = bytearray(0x1600)

    def put(offset, fmt, *values):
        struct.pack_into(fmt, raw, offset, *values)

    base = 0x180000000
    raw[:2] = b'MZ'
    put(0x3c, '<I', 0x80)
    raw[0x80:0x84] = b'PE\0\0'
    put(0x84, '<HH', 0x8664, 2)
    put(0x94, '<H', 0xf0)
    put(0x98, '<H', 0x20b)
    put(0xb0, '<Q', base)
    put(0x98 + 112 + 3 * 8, '<II', 0x2700, 24)
    for index, (name, rva, disk, size, flags) in enumerate((
            (b'.text', 0x1000, 0x400, 0x200, 0x60000020),
            (b'.rdata', 0x2000, 0x600, 0x1000, 0x40000040))):
        at = 0x188 + index * 40
        raw[at:at + len(name)] = name
        put(at + 8, '<IIII', size, rva, size, disk)
        put(at + 36, '<I', flags)
    raw[0x400] = raw[0x410] = 0xc3

    def data(rva, fmt, *values):
        put(0x600 + rva - 0x2000, fmt, *values)

    module = 0x2000
    data(module, '<QQQ', base + 0x2060, 2, base + 0x2100)
    raw[0x660:0x66c] = b'Fixture.dll\0'
    data(0x2100, '<QQ', base + 0x1000, base + 0x1010)
    registration = [0] * 16
    registration[6:8] = 2, base + 0x2300
    registration[10:14] = 1, base + 0x2500, 1, base + 0x2600
    data(0x2200, '<16Q', *registration)
    data(0x2300, '<QQ', base + 0x2400, base + 0x2410)
    data(0x2400, '<QI', 0, 0x120006)
    data(0x2410, '<QI', 0, 0x80006)
    data(0x2500, '<Q', base + 0x2520)
    data(0x2520, '<i', 0x18)
    data(0x2600, '<Q', base + 0x2620)
    data(0x2700, '<6I', 0x1000, 0x1001, 0x2800, 0x1010, 0x1011, 0x2804)
    data(0x2800, '<II', 1, 1)
    return metadata, raw


def test_native_registration_uses_tokens_and_verified_field_table(disk_registration):
    metadata, raw = disk_registration
    pe = DiskPe(raw)
    native = NativeMetadata(metadata, pe)
    module = native.module('Fixture.dll')
    assert module['rva'] == 0x2000 and module['table_rva'] == 0x2100
    assert native.methods[0]['native_rva'] == 0x1010
    assert native.methods[1]['native_rva'] == 0x1000
    assert native.fields(0) == [{'name': 'field', 'type_index': 1, 'attributes': 6,
                                 'offset': 0x18, 'type': 'System.Int32', 'static': False, 'value_type_object_header_included': False}]
    assert pe.function(0x1010) == (0x1010, 0x1011)
    assert pe.unwind_parent(0x1010) == 0x1010
    with pytest.raises(ValueError, match='outside disk-backed'):
        pe.offset(pe.base + 0x2fff, 8)


def test_native_registration_rejects_a_method_table_into_nonexecutable_data(disk_registration):
    metadata, raw = disk_registration
    struct.pack_into('<Q', raw, 0x700, 0x180002400)
    native = NativeMetadata(metadata, DiskPe(raw))
    with pytest.raises(ValueError, match='found 0'):
        native.module('Fixture.dll')


def test_native_registration_rejects_out_of_module_token(disk_registration):
    metadata, raw = disk_registration
    changed = bytearray(metadata)
    method_table = struct.unpack_from('<I', changed, 12 * 4)[0]
    struct.pack_into('<I', changed, method_table + 20, 0x06000003)
    native = NativeMetadata(changed, DiskPe(raw))
    with pytest.raises(ValueError, match='Invalid per-module method token'):
        native.module('Fixture.dll')


def test_chained_unwind_preserves_split_initialization_call_sites(disk_registration):
    _, raw = disk_registration
    struct.pack_into('<I', raw, 0x98 + 112 + 3 * 8 + 4, 36)
    struct.pack_into('<3I', raw, 0xd18, 0x1020, 0x1021, 0x2810)
    struct.pack_into('<4B3I', raw, 0xe10, 0x21, 0, 0, 0, 0x1000, 0x1001, 0x2800)
    pe = DiskPe(raw)
    assert pe.unwind_parent(0x1020) == 0x1000
    assert pe.function_fragments(0x1000) == [(0x1000, 0x1001), (0x1020, 0x1021)]
    assert pe.function_fragments(0x1010) == [(0x1010, 0x1011)]


def test_generic_method_uses_spec_and_registration_tables(disk_registration):
    metadata, raw = disk_registration
    base = 0x180000000
    def data(rva, fmt, *values):
        struct.pack_into(fmt, raw, 0x600 + rva - 0x2000, *values)
    code = [0] * 15
    code[2:4] = 1, base + 0x2a00
    code[13:15] = 1, base + 0x2a10
    data(0x2900, '<15Q', *code)
    data(0x2a00, '<Q', base + 0x1000)
    data(0x2a10, '<Q', base + 0x2000)
    data(0x2200 + 4 * 8, '<2Q', 1, base + 0x2a20)
    data(0x2200 + 8 * 8, '<2Q', 1, base + 0x2a30)
    data(0x2a20, '<4i', 0, 0, -1, -1)
    data(0x2a30, '<3i', 0, -1, 7)
    data(0x2a40, '<Q', 0xc0000001)
    native = NativeMetadata(metadata, DiskPe(raw))
    native.module('Fixture.dll')
    registration, methods = native.generic_methods({0})
    assert registration == base + 0x2900
    assert len(methods) == 1
    assert methods[0]['method_definition_index'] == 0
    assert methods[0]['native_rva'] == 0x1000
    assert methods[0]['method_instantiation_index'] == 7
    assert native.reference(base + 0x2a40) == {
        'kind': 'generic_method', 'method_spec_index': 0,
        'method_definition_index': 0, 'name': 'Fixture.SDK.First'}


def test_sdk_export_ordinals_and_forwarders_are_read_from_disk(disk_registration):
    _, raw = disk_registration
    def data(rva, fmt, *values):
        struct.pack_into(fmt, raw, 0x600 + rva - 0x2000, *values)
    struct.pack_into('<2I', raw, 0x98 + 112, 0x2b00, 0x100)
    data(0x2b00, '<IIHH7I', 0, 0, 0, 0, 0, 1, 2, 2, 0x2b40, 0x2b50, 0x2b60)
    data(0x2b40, '<2I', 0x1000, 0x2bb0)
    data(0x2b50, '<2I', 0x2b70, 0x2b90)
    data(0x2b60, '<2H', 1, 0)  # Names deliberately have reversed ordinal order.
    for rva, text in ((0x2b70, b'HgSdkInit\0'), (0x2b90, b'HgSdkSetExtraConfig\0')):
        raw[0x600 + rva - 0x2000:0x600 + rva - 0x2000 + len(text)] = text
    assert exports(DiskPe(raw)) == {
        'HgSdkInit': {'rva': 0x2bb0, 'forwarded': True},
        'HgSdkSetExtraConfig': {'rva': 0x1000, 'forwarded': False}}
    data(0x2b60, '<H', 2)
    with pytest.raises(ValueError, match='ordinal'):
        exports(DiskPe(raw))


def test_config_name_refs_keep_relative_prefix_and_do_not_match_sdk_suffix(disk_registration):
    _, raw = disk_registration
    offset = 0x1000
    for text in ('/U8Data/config/u8ExtraConfig.bin', 'sdk_hgsdk_config.bin',
                 'sdk_hgsdk_config.gryph'):
        value = text.encode('utf-16-le') + b'\0\0'
        raw[offset:offset + len(value)] = value
        offset += len(value)
    references = list(config_strings(DiskPe(raw)))
    assert {row['literal_path'] for row in references} == {
        '/U8Data/config/u8ExtraConfig.bin', 'sdk_hgsdk_config.bin', 'sdk_hgsdk_config.gryph'}
    assert len(references) == 3  # config.bin must not match the suffix inside sdk_hgsdk_config.bin.


def test_sdk_hash_mismatch_stops_before_any_disassembler(tmp_path, monkeypatch):
    path = tmp_path / 'U8SDK.dll'
    path.write_bytes(b'untrusted input')
    def unexpected(*args, **kwargs):
        pytest.fail('An unverified SDK reached the disassembler')
    monkeypatch.setattr('native_pc.inspect_sdk_pe.subprocess.check_output', unexpected)
    with pytest.raises(ValueError, match='SHA-256 mismatch'):
        inspect_sdk_pe(path, '0' * 64, tmp_path / 'not-executed.exe')


def test_unwind_ranges_must_stay_in_executable_sections(disk_registration):
    _, raw = disk_registration
    struct.pack_into('<I', raw, 0xd04, 0x2001)
    with pytest.raises(ValueError, match='outside executable'):
        DiskPe(raw)


def test_missing_chained_unwind_parent_is_not_a_bounded_prefix(disk_registration):
    _, raw = disk_registration
    struct.pack_into('<4B3I', raw, 0xe00, 0x21, 0, 0, 0, 0x1050, 0x1051, 0x2804)
    with pytest.raises(ValueError, match='Chained unwind target missing'):
        DiskPe(raw).function_fragments(0x1000)
