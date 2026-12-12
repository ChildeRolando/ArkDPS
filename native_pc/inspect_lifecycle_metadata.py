"""Read selected lifecycle or SDK routing declarations from a v29 metadata file.

No process handle, DLL loading, runtime getter or game connection is used.
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct


SDK_ROUTING_METHODS = {
    'Torappu.Network.NetworkOptions': {
        'GetActiveRouterUrl', 'GetActiveGameUpdateV2ApiUrl', 'BuildGameUpdateV2ApiUrl',
        'GetActiveGameConfigPlatformUrl', 'BuildRemoteConfigUrl', 'BuildNetworkConfigUrl', 'GetConfigByType',
    },
    'Torappu.Network.NetworkOptions.RouteConfig': set(),
    'Torappu.Network.NetworkOptions.ServerType': set(),
    'Torappu.Config.NetworkConfig': set(),
    'Torappu.Config.GameUpdateRequestUtils': {'CreateGetLatestGameRequest'},
    'Torappu.Config.U8Config': {'ConfirmExtraConfig', '_ValidateGameConfig', 'get_extraConfig'},
    'Torappu.Config.U8Config.InitExtConfig': set(),
    'Torappu.Config.U8Config.InitExtConfig.GameConfig': set(),
    'Torappu.Config.U8Config.InitExtConfig.NetworkOptions': set(),
    'U8.SDK.U8SDKInterface': {
        'PublicLoadExtraConfig', 'LoadExtraConfig', 'get_Instance', 'PublicInit', 'V2PublicInit', 'Init', 'V2Init',
    },
    'U8.SDK.SDKInterfaceDefault': {'LoadExtraConfig'},
    'U8.SDK.SDKInterfaceWIN': {
        'HGU8SDKLoadExtraConfig', 'HGU8SDKV2Init', 'HGU8SDKPreInit', 'HGU8SDKInit', 'LoadExtraConfig', 'Init', 'V2Init',
    },
}


def table_rows(start, count, table_bytes, row_size):
    if count > 0 and (start < 0 or start + count > table_bytes // row_size):
        raise ValueError('invalid metadata row range')
    return range(start, start + count)


def inspect(path, *, profile='lifecycle', expected_sha256=None):
    if profile not in {'lifecycle', 'sdk-routing'}:
        raise ValueError('unknown metadata profile')
    raw = Path(path).read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if expected_sha256 is not None and digest != expected_sha256.lower():
        raise ValueError('metadata SHA-256 mismatch')
    if len(raw) < 320:
        raise ValueError('truncated metadata header')
    header = struct.unpack_from('<80I', raw)
    if header[:2] != (0xFAB11BAF, 29) or any(header[column] % width for column, width in (
            (41, 92), (13, 32), (17, 12), (23, 12), (25, 12))):
        raise ValueError('unsupported metadata schema')
    for offset, size in (header[6:8], header[12:14], header[16:18], header[18:20],
                         header[22:24], header[24:26], header[40:42]):
        if offset + size > len(raw):
            raise ValueError('truncated metadata table')
    def text(index):
        if not 0 <= index < header[7]:
            raise ValueError('invalid string index')
        start = header[6] + index
        return raw[start:raw.index(0, start, header[6] + header[7])].decode('utf-8')
    definitions = [struct.unpack_from('<17i8H2I', raw, header[40] + index * 92)
                   for index in range(header[41] // 92)]
    byval = {row[2]: index for index, row in enumerate(definitions)}
    def name(index):
        row = definitions[index]
        if row[3] in byval:
            return name(byval[row[3]]) + '.' + text(row[0])
        return '.'.join(part for part in (text(row[1]), text(row[0])) if part)
    def typename(index):
        return name(byval[index]) if index in byval else 'type-index:' + str(index)
    selected = {'Torappu.Battle.' + item for item in ('BObject', 'Character', 'BasicSkill',
        'BattleController', 'Entity.FinishReason', 'Ability.FinishReason')}
    if profile == 'sdk-routing':
        selected = SDK_ROUTING_METHODS.keys()
    defaults = {struct.unpack_from('<3i', raw, header[16] + index)[0]:
                struct.unpack_from('<3i', raw, header[16] + index)[1:]
                for index in range(0, header[17], 12)}
    def default_int(offset):
        if not 0 <= offset < header[19]:
            raise ValueError('invalid enum default offset')
        first = raw[header[18] + offset]
        # All selected real enum values fit the v29 signed compressed byte.
        if first >= 0x80:
            raise ValueError('unsupported selected enum default')
        return -(first // 2) - 1 if first & 1 else first // 2
    result = dict(metadata_version=29, metadata_sha256=digest,
                  metadata_bytes=len(raw), source='Disk metadata only; field offsets remain runtime-verified', types={})
    if profile == 'sdk-routing':
        result.update(profile=profile, source='Disk declarations only; call sites and runtime behavior are unverified')
    wanted = {'Born', 'OnCharacterFinished', 'OnCastFinish', 'OnAfterSkill', 'OnSkillStart',
              'SwitchToSkillState', 'OnSkillCastSucceed', 'OnSkillFinish', 'SwitchOutFromSkillState'}
    for index, row in enumerate(definitions):
        full = name(index)
        if full not in selected:
            continue
        item = dict(type_definition_index=index, byval_type_index=row[2], declaring_type=typename(row[3]),
                    methods=[], enum_literals={})
        method_names = SDK_ROUTING_METHODS[full] if profile == 'sdk-routing' else wanted
        for method_index in table_rows(row[9], row[17], header[13], 32):
            method = struct.unpack_from('<6i4H', raw, header[12] + method_index * 32)
            method_name = text(method[0])
            if method_name not in method_names:
                continue
            parameters = []
            for parameter_index in table_rows(method[3], method[-1], header[23], 12):
                parameter = struct.unpack_from('<3i', raw, header[22] + parameter_index * 12)
                parameters.append(dict(name=text(parameter[0]), type=typename(parameter[2]), type_index=parameter[2]))
            entry = dict(method_definition_index=method_index, name=method_name,
                         return_type=typename(method[2]), parameters=parameters, flags=method[6],
                         static=bool(method[6] & 0x10))
            if profile == 'sdk-routing':
                entry.update(return_type_index=method[2], pinvoke=bool(method[6] & 0x2000),
                             implementation_flags=method[7])
            item['methods'].append(entry)
        if profile == 'sdk-routing':
            item['fields'] = []
        selected_enum = full.endswith(('.FinishReason', '.ServerType'))
        if profile == 'sdk-routing' or selected_enum:
            for field in table_rows(row[8], row[19], header[25], 12):
                definition = struct.unpack_from('<3i', raw, header[24] + field * 12)
                if profile == 'sdk-routing':
                    item['fields'].append(dict(name=text(definition[0]), type=typename(definition[1]),
                                               type_index=definition[1]))
                if selected_enum and field in defaults:
                    item['enum_literals'][text(definition[0])] = default_int(defaults[field][1])
        result['types'][full] = item
    if missing := selected - result['types'].keys():
        raise ValueError(f'missing selected metadata types: {", ".join(sorted(missing))}')
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('metadata', type=Path)
    parser.add_argument('--profile', choices=('lifecycle', 'sdk-routing'), default='lifecycle')
    parser.add_argument('--sha256', help='Require this SHA-256 before parsing the input')
    args = parser.parse_args()
    try:
        result = inspect(args.metadata, profile=args.profile, expected_sha256=args.sha256)
    except (OSError, ValueError) as error:
        parser.exit(1, f'{error}\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
