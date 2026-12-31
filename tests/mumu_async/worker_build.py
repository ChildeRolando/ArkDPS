"""Build the test VM using the PC runtime's verified, patched QuickJS."""
from pathlib import Path
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from native_pc.native_event_runtime import build as pc


def compile_vm(dest, cache, compiler, platform_flags):
    archive = next(a for a in pc.ARCHIVES if a[0] == pc.QUICKJS_DIRECTORY + '.tar.xz')
    pc.extract_archive(pc.dependency(cache, archive, offline=True), dest)
    source = dest / pc.QUICKJS_DIRECTORY
    pc.apply_quickjs_patch(source, (pc.SOURCE / pc.QUICKJS_PATCH).read_bytes())
    flags = ['-O2', '-fwrapv', '-D_GNU_SOURCE', '-DCONFIG_VERSION="2025-09-13"']
    objects = []
    for c in pc.quickjs_c_sources(source):
        obj = dest / (c.stem + '.o')
        subprocess.run([compiler, *platform_flags, *flags, '-c', c, '-o', obj], check=True, timeout=120)
        objects.append(obj)
    # On Windows the archive's VERSION shadows libc++'s <version>.
    includes = dest / 'quickjs-headers'
    includes.mkdir()
    for header in source.glob('*.h'):
        shutil.copyfile(header, includes / header.name)
    return includes, objects


def build_host(dest, cache):
    dest.mkdir(exist_ok=False, parents=True)
    source, objects = compile_vm(dest, cache, shutil.which('gcc'), ['-D__USE_MINGW_ANSI_STDIO'])
    subprocess.run([shutil.which('g++'), '-O2', '-std=c++17', '-I', source,
                    '-DOWNED_HOST_TEST', HERE / 'worker.cpp', *objects, '-static', '-o', dest / 'qhost.exe'],
                   check=True, timeout=120)


if __name__ == '__main__':
    build_host(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
