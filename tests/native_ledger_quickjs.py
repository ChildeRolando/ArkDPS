"""Build the ledger fixtures with the current runtime's patched QuickJS, offline."""
from functools import cache
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import mkdtemp

import pytest

from native_pc.native_event_runtime import build

ROOT = Path(__file__).resolve().parents[1]


def dependency_cache():
    caches = [build.DEFAULT_OUTPUT.parent / 'dependencies',
              ROOT / 'runtime/atomic-ledger-formula-nominal/native/dependencies']
    return Path(os.environ.get('ARKDPS_NATIVE_DEPENDENCIES') or next(
        (p for p in caches if all((p / entry[0]).is_file() for entry in build.ARCHIVES)), caches[0]))


@cache
def native_ledger_stage(base):
    """Use the DLL build's pinned source and patch, never pre-rc.60 object files.

    The normal runtime build populates its dependency cache, or point
    ARKDPS_NATIVE_DEPENDENCIES at a copy of those verified archives.
    """
    stage = Path(mkdtemp(prefix="ledger-quickjs-", dir=base))
    cache = dependency_cache()
    cc = shutil.which('gcc')
    if not cc:
        pytest.skip('the owned QuickJS fixture needs the native C compiler')
    if not (cache / 'json.hpp').is_file():
        pytest.skip('requires pinned offline json.hpp; no download')
    (stage / 'json.hpp').write_bytes(build.dependency(cache, build.JSON_FILES[0], offline=True))
    for entry in build.ARCHIVES:
        if not (cache / entry[0]).is_file():
            pytest.skip(f'requires pinned offline dependency {entry[0]}; no download')
        build.extract_archive(build.dependency(cache, entry, offline=True), stage)
    quickjs = stage / build.QUICKJS_DIRECTORY
    minhook = stage / build.MINHOOK_DIRECTORY / 'include'
    build.apply_quickjs_patch(quickjs, (build.SOURCE / build.QUICKJS_PATCH).read_bytes())
    headers = stage / 'quickjs-headers'
    headers.mkdir()
    for path in quickjs.glob('*.h'):
        shutil.copyfile(path, headers / path.name)
    # As in build_owned_bounded_replay, the bridge runs from the current
    # source file. The unused installer still needs compile-time declarations.
    for name in ('bridge', 'publication', 'cold_plan'):
        (stage / f'{name}_source.h').write_text(
            f'inline constexpr const char arkdps_{name}_source[]="";\n', encoding='ascii')
    flags = build.native_c_flags(quickjs, minhook)
    shutil.copyfile(minhook / "MinHook.h", stage / "MinHook.h")
    for i, path in enumerate(build.quickjs_c_sources(quickjs)):
        obj = stage / f'object-{i}.o'
        subprocess.run([cc, *flags, '-c', str(path), '-o', str(obj)], check=True, timeout=90)
    return stage
