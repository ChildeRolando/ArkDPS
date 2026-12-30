"""Check the owned nested HP scene on the host using compiler entry/exit events."""
from pathlib import Path
import shutil
import subprocess

import pytest


def test_owned_hp_scene(tmp_path):
    compiler = shutil.which('g++')
    if compiler is None:
        pytest.skip('The owned HP scene test requires g++')
    source = Path(__file__).with_name('mumu_async') / 'owned_hp.cpp'
    obj = tmp_path / 'owned_hp.o'
    binary = tmp_path / 'owned-hp.exe'
    flags = [compiler, '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror']
    build = subprocess.run([*flags, '-finstrument-functions', '-c', str(source), '-o', str(obj)],
                           capture_output=True, text=True, timeout=30)
    assert build.returncode == 0, build.stderr
    harness = r"""
#include <cassert>
#include <cstdint>
#include <thread>

using U = std::uint64_t;
extern "C" void owned_apply(volatile U*, volatile U*, volatile U*);
extern "C" void owned_set(volatile U*, U);
extern "C" U owned_scene();
extern "C" U owned_frame();

static volatile U parent[] = {10,510,1,20,0};
static volatile U child[] = {11,510,1,7,0};
static volatile U target[] = {510,100};
static unsigned edge;
static bool scene;

static void visit(void* fn, bool entry) {
    char event;
    if (fn == reinterpret_cast<void*>(owned_apply)) event = entry ? 'A' : 'a';
    else if (fn == reinterpret_cast<void*>(owned_set)) event = entry ? 'S' : 's';
    else return;
    const unsigned i = edge++;
    assert(i < 8 && event == "ASsASsaa"[i]);
    if (scene) {
        assert(owned_frame() == 30);
        if (i == 0) std::thread([] { assert(owned_frame() == 0); }).join();
        return;
    }
    constexpr U hp[] = {100,100,80,80,80,73,73,73};
    assert(owned_frame() == 0 && target[0] == 510 && target[1] == hp[i]);
    assert(parent[4] == (i < 3 ? 0 : U{0}-20));
    if (i < 7) assert(child[4] == (i < 6 ? 0 : U{0}-7));
    else for (auto& word : child) assert(word == UINT64_MAX);
}

extern "C" void __cyg_profile_func_enter(void* fn, void*) { visit(fn, true); }
extern "C" void __cyg_profile_func_exit(void* fn, void*) { visit(fn, false); }

int main() {
    owned_apply(parent, target, child);
    assert(edge == 8 && target[1] == 73 && parent[4] == U{0}-20);
    scene = true;
    for (unsigned i=0; i<2; ++i) {
        edge = 0;
        assert(owned_frame() == 0 && owned_scene() == 73);
        assert(edge == 8 && owned_frame() == 0);
    }
}
"""
    link = subprocess.run([*flags, '-pthread', '-static', str(obj), '-x', 'c++', '-', '-o', str(binary)],
                          input=harness, capture_output=True, text=True, timeout=30)
    assert link.returncode == 0, link.stderr
    result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
