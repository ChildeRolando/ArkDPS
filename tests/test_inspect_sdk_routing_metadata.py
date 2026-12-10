import hashlib
import struct

import pytest

from native_pc import inspect_lifecycle_metadata as metadata


@pytest.fixture
def routing_metadata(tmp_path, monkeypatch):
    strings = bytearray(b'\0')

    def name(value):
        offset = len(strings)
        strings.extend(value.encode() + b'\0')
        return offset

    def type_row(namespace, short_name, index, methods, fields):
        return struct.pack('<17i8H2I', name(short_name), name(namespace), index, -1,
                           0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
                           methods, 0, fields, 0, 0, 0, 0, 0, 0, 0)

    types = b''.join((type_row('U8.SDK', 'SDKInterfaceWIN', 1, 2, 1),
                      type_row('System', 'Void', 2, 0, 0), type_row('System', 'Int32', 3, 0, 0)))
    methods = (struct.pack('<6i4H', name('HGU8SDKLoadExtraConfig'), 1, 2, 0, 0, 0, 0x2016, 0x80, 0, 1)
               + struct.pack('<6i4H', name('Unrelated'), 1, 2, -1, 0, 0, 0, 0, 0, 0))
    parameters = struct.pack('<3i', name('index'), 0, 3)
    fields = struct.pack('<3i', name('fixtureField'), 9, 0)

    tables = bytearray()
    header = [0xFAB11BAF, 29] + [0] * 78
    for offset, table in ((6, strings), (12, methods), (22, parameters), (24, fields), (40, types)):
        header[offset:offset + 2] = (320 + len(tables), len(table))
        tables.extend(table)
    raw = struct.pack('<80I', *header) + tables
    path = tmp_path / 'fixture-metadata.dat'
    path.write_bytes(raw)
    owner = 'U8.SDK.SDKInterfaceWIN'
    monkeypatch.setattr(metadata, 'SDK_ROUTING_METHODS', {owner: {'HGU8SDKLoadExtraConfig'}})
    return path, owner, hashlib.sha256(raw).hexdigest()


def test_sdk_routing_profile_reports_scoped_disk_declarations(routing_metadata):
    path, owner, digest = routing_metadata
    report = metadata.inspect(path, profile='sdk-routing', expected_sha256=digest)
    assert report['metadata_sha256'] == digest and report['metadata_version'] == 29
    row = report['types'][owner]
    assert row['fields'] == [{'name': 'fixtureField', 'type': 'type-index:9', 'type_index': 9}]
    assert row['methods'] == [{
        'name': 'HGU8SDKLoadExtraConfig', 'method_definition_index': 0, 'return_type': 'System.Void',
        'return_type_index': 2, 'parameters': [{'name': 'index', 'type': 'System.Int32', 'type_index': 3}],
        'flags': 0x2016, 'implementation_flags': 0x80, 'static': True, 'pinvoke': True,
    }]


def test_sdk_routing_rejects_wrong_hash_and_out_of_table_parameters(routing_metadata):
    path, _, _ = routing_metadata
    with pytest.raises(ValueError, match='metadata SHA-256 mismatch'):
        metadata.inspect(path, profile='sdk-routing', expected_sha256='0' * 64)
    raw = bytearray(path.read_bytes())
    method_offset = struct.unpack_from('<I', raw, 12 * 4)[0]
    struct.pack_into('<i', raw, method_offset + 3 * 4, 1)
    path.write_bytes(raw)
    with pytest.raises(ValueError, match='invalid metadata row range'):
        metadata.inspect(path, profile='sdk-routing')
