"""Test Windows thread identity caching on the production capture lane manager."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import ctypes
import json
import shutil
import subprocess
import sys
from threading import Event

import pytest


@pytest.mark.skipif(sys.platform != 'win32', reason='requires Windows thread handles')
def test_native_lane_thread_identity(tmp_path):
    compiler = shutil.which('g++')
    if not compiler:
        pytest.skip('native thread fixture requires g++')
    source = Path(__file__).with_name('native_lane_thread_identity.cpp')
    headers = source.parents[1] / 'native_pc' / 'native_event_runtime'
    binary = tmp_path / 'lane-thread-identity.exe'
    subprocess.run(
        [compiler, '-std=c++17', '-O2', '-static', '-pthread', '-Wall', '-Wextra',
         '-Werror', '-I', str(headers), str(source), '-o', str(binary)],
        check=True, capture_output=True, text=True, timeout=60,
    )
    subprocess.run([str(binary)], check=True, capture_output=True, text=True, timeout=30)


def loaded_threads(dll_path, use_static):
    kernel = ctypes.windll.kernel32
    kernel.TlsAlloc.restype = ctypes.c_uint32
    slots = []
    reports = {}
    began, loaded = Event(), Event()
    count = 100000

    def visit():
        elapsed = ctypes.c_double()
        queries = dll.visit_saturated(count, ctypes.byref(elapsed))
        assert queries == (1 if use_static else count + 1)
        return dict(queries=queries, ns_per_current=elapsed.value)

    def preexisting():
        began.set()
        assert loaded.wait(15)
        return visit()

    try:
        with ThreadPoolExecutor(max_workers=1) as before:
            old = before.submit(preexisting)
            assert began.wait(10)
            while not slots or slots[-1] < 64:
                slot = kernel.TlsAlloc()
                assert slot != 0xffffffff
                slots.append(slot)
            dll = ctypes.CDLL(str(dll_path))
            dll.visit_saturated.argtypes = [ctypes.c_uint, ctypes.POINTER(ctypes.c_double)]
            dll.visit_saturated.restype = ctypes.c_uint
            loaded.set()
            reports['existing_before_load'] = old.result(15)
            with ThreadPoolExecutor(max_workers=1) as after:
                reports['created_after_load'] = after.submit(visit).result(15)
        if use_static:
            with ThreadPoolExecutor(max_workers=1) as contracts:
                contracts.submit(dll.check_thread_contracts).result(20)
    finally:
        loaded.set()
        for slot in slots:
            assert kernel.TlsFree(slot)
    print(json.dumps(dict(backend='static_tls' if use_static else 'per_entry_query',
                          iterations=count, first_high_slot=slots[-1], threads=reports)))


@pytest.mark.skipif(sys.platform != 'win32', reason='requires Windows DLL loading and thread handles')
def test_loaded_static_tls_after_low_slots_exhausted(tmp_path):
    from native_pc.native_event_runtime.build import compile_thread_birth_tls

    cpp = shutil.which('g++')
    if not cpp or not shutil.which('clang'):
        pytest.skip('native TLS loader fixture requires MinGW-w64 and Clang')
    source = Path(__file__).with_name('native_lane_thread_identity.cpp')
    headers = source.parents[1] / 'native_pc' / 'native_event_runtime'
    tls = tmp_path / 'thread-birth.o'
    backend = compile_thread_birth_tls(headers / 'thread_birth_tls.c', tls)
    objdump = Path(cpp).with_name('objdump.exe')
    # objdump echoes the argument in its system code page. Only the ASCII object
    # name belongs in the symbol report, even when pytest uses a Unicode directory.
    symbols = subprocess.check_output([str(objdump), '-h', '-t', '-r', tls.name], cwd=tmp_path, text=True)
    assert '_tls_index' in symbols and 'arkdps_thread_birth_cache' in symbols
    nm = Path(cpp).with_name('nm.exe')
    undefined = subprocess.check_output([str(nm), '-u', tls.name], cwd=tmp_path, text=True)
    assert '.tls$' in symbols and undefined.split() == ['U', '_tls_index']
    (tmp_path / 'thread-birth-symbols.txt').write_text(symbols, encoding='utf-8')
    runs = []
    for name in ('baseline', 'static'):
        binary = tmp_path / (name + '.dll')
        extra = ['-DARKDPS_NATIVE_THREAD_BIRTH_TLS=1', str(tls)] if name=='static' else []
        subprocess.run([cpp, '-std=c++17', '-O2', '-static', '-shared', '-pthread',
                        '-Wall', '-Wextra', '-Werror', '-I', str(headers), str(source), *extra,
                        '-o', str(binary)], check=True, capture_output=True, text=True, timeout=60)
        run = subprocess.run([sys.executable, __file__, str(binary), name], check=True,
                             capture_output=True, text=True, timeout=60)
        runs.append(json.loads(run.stdout))
    (tmp_path / 'static-tls-receipt.json').write_text(json.dumps(dict(build=backend, runs=runs), indent=2))


if __name__=='__main__':
    loaded_threads(Path(sys.argv[1]), sys.argv[2]=='static')
