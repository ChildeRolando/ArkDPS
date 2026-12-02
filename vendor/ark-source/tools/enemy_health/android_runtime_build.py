"""Select a certified MuMu collector layout by the installed ARM64 build."""
from dataclasses import dataclass
import re


@dataclass(frozen=True)
class AndroidRuntimeBuild:
    reference_version: str
    il2cpp_sha256: str
    metadata_sha256: str
    build_note_rva: int
    build_note: bytes
    class_slots: dict[str, tuple[int, int]]
    class_table_rva: int
    character_data_offset: int
    enemy_tile_offset: int


CERTIFIED_ANDROID_BUILDS = (
    AndroidRuntimeBuild(
        reference_version='2.7.91',
        il2cpp_sha256='8cc0ab1328afd3c9d0d5674f4be300c5f2368a8a36d02fc293e9345e153b973e',
        metadata_sha256='cfb33cca91580e3aa19372b965fad93e184cb8e3bb3c2fef1a61c3100c89d0c0',
        build_note_rva=0x3980,
        build_note=bytes.fromhex('040000001400000003000000474e550077700271cee91e0d79e4e78f302a20b6aa54e6f9'),
        class_slots={
            'BattleController': (0xCF2E378, 10186),
            'GameFlowController': (0xCF37258, 1328),
            'SquadPage': (0xCF4AC00, 18479),
        },
        class_table_rva=0xD38B4B8,
        character_data_offset=0x538,
        enemy_tile_offset=0x360,
    ),
    AndroidRuntimeBuild(
        reference_version='2.8.01',
        il2cpp_sha256='5fc9093352c4d1aa83c8183a374360cdad7a38270ec4ab8455e4abbf72789c34',
        metadata_sha256='bec7733070d3c621fe90723d5c5d44eb47199e69323323d04d1b4ae9070d22fd',
        build_note_rva=0x3980,
        build_note=bytes.fromhex('040000001400000003000000474e5500544443a5aab1a948fece642668c10c419d6c79ff'),
        class_slots={
            'BattleController': (0xD0FAFC0, 10262),
            'GameFlowController': (0xD103F50, 1330),
            'SquadPage': (0xD117C38, 18700),
        },
        class_table_rva=0xD5631C8,
        character_data_offset=0x558,
        enemy_tile_offset=0x398,
    ),
)

_APK_PATH = re.compile(r'package:(/data/app/[a-zA-Z0-9._~/=-]+/base\.apk)')
_SHA256_LINE = re.compile(r'([0-9a-f]{64})\s+-')
_BUILD_MEMBERS = (
    'lib/arm64-v8a/libil2cpp.so',
    'assets/bin/Data/Managed/Metadata/global-metadata.dat',
)
_EMPTY_SHA256 = 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855'


def read_android_fingerprint(shell, package: str) -> tuple[str, str] | None:
    """Hash only the two build members on-device, without copying the APK."""
    if re.fullmatch(r'[a-zA-Z0-9_.]+', package) is None:
        return None
    paths = shell(f'pm path {package}', timeout=8).splitlines()
    bases = [match[1] for line in paths if (match := _APK_PATH.fullmatch(line.strip()))]
    if len(bases) != 1:
        return None
    apk, = bases
    # Android's package path is constrained above. pipefail rejects a failed or
    # truncated extraction even when sha256sum could still digest its output.
    commands = (f"unzip -p '{apk}' '{member}' | sha256sum" for member in _BUILD_MEMBERS)
    result = shell('set -o pipefail; ' + ' && '.join(commands), timeout=20)
    lines = [_SHA256_LINE.fullmatch(line.strip()) for line in result.splitlines()]
    if len(lines) != 2 or any(match is None or match[1] == _EMPTY_SHA256 for match in lines):
        return None
    return (lines[0][1], lines[1][1])


def certified_android_build(fingerprint: tuple[str, str]) -> AndroidRuntimeBuild | None:
    return next((build for build in CERTIFIED_ANDROID_BUILDS
                 if (build.il2cpp_sha256, build.metadata_sha256) == fingerprint), None)
