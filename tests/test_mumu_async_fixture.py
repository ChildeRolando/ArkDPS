"""Exercise an owned arithmetic fixture locally, with no Android runtime."""
from pathlib import Path
import re
import shutil
import subprocess

import pytest


SOURCE = Path(__file__).with_name('mumu_async') / 'fixture.c'
FLAGS = ['-std=c11', '-ffreestanding', '-O2', '-Wall', '-Wextra', '-Werror']


def test_fixture_host_arithmetic_and_reuse(tmp_path):
    gcc = shutil.which('gcc')
    if gcc is None:
        pytest.skip('Local freestanding C fixture requires GCC')
    binary = tmp_path / 'mumu-fixture.exe'
    harness = r"""
#include "fixture.c"
#define CHECK(condition) do { if (!(condition)) return __LINE__; } while (0)
int main(void) {
    const u64 high = (u64)1 << 40;
    CHECK(mumu_args12(1,0,0,0,0,0,0,2,3,4,5,high) == 1+16+27+40+55+12*high);
    Quad q = mumu_quad(~(u64)1);
    CHECK(q.a == ~(u64)1 && q.b == ~(u64)0 && q.c == 0 && q.d == 1);
    CHECK(mumu_fp(-4.25, 1.125) == -7.375);

    volatile u64 pair[] = {19, 23};
    CHECK(mumu_child(7, pair) == 50);
    CHECK(pair[0] == 19 && pair[1] == 24);
    CHECK(mumu_parent(8, pair) == 53);
    CHECK(pair[0] == 19 && pair[1] == 25);

    CHECK(mumu_batch(17, 0) == 0);
    CHECK(mumu_batch(0, 1) == 645);
    const u32 first = 0xfffffffeu;
    const u32 count = 257;
    const u64 expected = count * (87 * ((u64)first + (count - 1)/2) + 645);
    CHECK(mumu_batch(first, count) == expected);
    CHECK(mumu_batch(1, 3) == 2457);
    CHECK(mumu_batch(first, count) == expected);
    return 0;
}
"""
    build = subprocess.run([gcc, *FLAGS, '-x', 'c', '-', '-o', str(binary)],
                           cwd=SOURCE.parent, input=harness, capture_output=True, text=True, timeout=30)
    assert build.returncode == 0, build.stderr
    run = subprocess.run([str(binary)], capture_output=True, text=True, timeout=10)
    assert run.returncode == 0, f'Fixture harness line {run.returncode} failed: {run.stderr}'


def test_optimized_android_abi_and_call_order():
    # Check target IR even on a host with only the Clang frontend for ARM.
    clang = shutil.which('clang')
    if clang is None:
        pytest.skip('Android ABI check requires Clang')
    build = subprocess.run([clang, '--target=aarch64-linux-android24', *FLAGS, '-fPIC',
                            '-fvisibility=hidden', '-S', '-emit-llvm', SOURCE.name, '-o', '-'],
                           cwd=SOURCE.parent, capture_output=True, text=True, timeout=30)
    assert build.returncode == 0, build.stderr
    ir = build.stdout
    assert re.search(r'target triple = "aarch64-.*android24"', ir)
    functions = {name: (signature, body) for signature, name, body in re.findall(
        r'^(define [^\n]*?@mumu_(\w+)\([^\n]*)\n(.*?)^}', ir, re.MULTILINE | re.DOTALL)}
    assert set(functions) == {'args12', 'quad', 'fp', 'child', 'parent', 'batch'}
    for signature, _ in functions.values():
        assert 'hidden' not in signature and 'internal' not in signature
    assert functions['args12'][0].count('i64') == 13  # result and twelve inputs
    assert 'sret' in functions['quad'][0]
    assert functions['fp'][0].count('double') == 3

    parent = functions['parent'][1]
    batch = functions['batch'][1]
    assert re.findall(r'@mumu_(\w+)\(', parent) == ['child']
    assert re.findall(r'@mumu_(\w+)\(', batch) == ['args12', 'quad', 'fp', 'parent']
    before, after = batch.split('@mumu_parent(')
    assert before.count('store volatile i64') == 2
    assert after.count('store volatile i64 -1') == 2
