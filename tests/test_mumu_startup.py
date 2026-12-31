"""Exercise the bounded failure transport in the production worker."""
import json
from pathlib import Path
import shutil
import subprocess

import pytest


def test_startup_failure_has_no_raw_message_and_grants_no_ready(tmp_path):
    cxx = shutil.which('g++') or shutil.which('clang++')
    if not cxx:
        pytest.skip('C++17 compiler not installed')
    root = Path(__file__).resolve().parents[1]
    program = tmp_path / 'report.cpp'
    program.write_text(r'''#include "mumu/native/android_startup.h"
using namespace arkdps::android;
int main() {
    StartupFailure state;
    if (state.reply[0]) return 1;
    state.record(StartupPhase::worker, "private\n    at f (event-probe.js:104:9)");
    puts(state.reply);
    state.record(StartupPhase::readiness, "/private/device.js:55");
    puts(state.reply);
    state.record(StartupPhase::cursor, "event-probe.js:1234567");
    puts(state.reply);
    state.record(StartupPhase::publish);
    puts(state.reply);
    state.record(StartupPhase::worker, "native-bridge.js:14");
    puts(state.reply);
}
''', encoding='utf8')
    binary = tmp_path / 'report.exe'
    subprocess.run([cxx, '-std=c++17', '-I', str(root), str(program), '-o', str(binary)], check=True)
    lines = subprocess.check_output([str(binary)], text=True).splitlines()
    assert [json.loads(line) for line in lines] == [
        {'ready': False, 'error': 'Android native worker initialization failed [' + label + ']'}
        for label in ['worker event-probe.js:104', 'readiness none:0', 'cursor none:0',
                      'publish none:0', 'worker native-bridge.js:14']]


def test_module_resolution_requires_one_loaded_image_and_matching_owner(tmp_path):
    cxx = shutil.which('g++') or shutil.which('clang++')
    if not cxx:
        pytest.skip('C++17 compiler not installed')
    root = Path(__file__).resolve().parents[1]
    # Loader contract test. Use the real product header on hosts without Bionic.
    (tmp_path / 'link.h').write_text(r'''
#define PT_LOAD 1
#ifndef PATH_MAX
#define PATH_MAX 4096
#endif
struct Segment {unsigned p_type, p_vaddr, p_memsz;};
struct dl_phdr_info {
    const char* dlpi_name;
    unsigned dlpi_addr, dlpi_phnum;
    Segment* dlpi_phdr;
};
extern int scenario;
inline int dl_iterate_phdr(int (*visit)(dl_phdr_info*,std::size_t,void*),void* ctx) {
    Segment s{PT_LOAD,0,256};
    dl_phdr_info image{"/test/app/libil2cpp.so",4096,1,&s};
    if(scenario==1)return 0;
    if(visit(&image,sizeof(image),ctx))return 1;
    if(scenario==2) return visit(&image,sizeof(image),ctx);
    return 0;
}
''', encoding='utf8')
    (tmp_path / 'dlfcn.h').write_text(r'''
#include <cstddef>
#include <cstring>
#include <cassert>
constexpr int RTLD_NOLOAD=4, RTLD_NOW=2;
struct Dl_info { void* dli_fbase; };
int scenario=0, refs=0;
inline void* dlopen(const char* name,int flags) {
    assert(flags==(RTLD_NOW|RTLD_NOLOAD));
    if(strcmp(name,"/test/app/libil2cpp.so")!=0 || scenario==3) return nullptr;
    ++refs;
    return &refs;
}
inline void* dlsym(void* h,const char* name) {
    assert(h==&refs && refs==1 && !strcmp(name,"il2cpp_test"));
    return scenario==4?nullptr:reinterpret_cast<void*>(scenario==5?8192:4132);
}
inline int dladdr(void*,Dl_info* info) {
    assert(refs==1);
    info->dli_fbase=reinterpret_cast<void*>(scenario==6?8192:4096);
    return 1;
}
inline int dlclose(void* h) {assert(h==&refs && refs==1); --refs;return 0;}
''', encoding='utf8')
    program = tmp_path / 'identity.cpp'
    program.write_text(r'''
#include "mumu/native/android_module.h"
using namespace arkdps::android;
int main(int argc,char** argv) {
    scenario=argv[1][0]-'0';
    try {
        auto address=exported(library,"il2cpp_test");
        assert(!scenario && address==reinterpret_cast<void*>(4132));
        puts("ok");
    } catch (const std::exception& err) {
        StartupFailure report;
        report.record(StartupPhase::worker,err.what());
        puts(report.reply);
    }
    assert(!refs);
}
''', encoding='utf8')
    binary = tmp_path / 'identity.exe'
    subprocess.run([cxx, '-std=c++17', '-I', str(tmp_path), '-I', str(root), str(program),
                    '-o', str(binary)], check=True)
    for scenario, code in enumerate(('ok', 'image-identity', 'image-identity', 'image-handle',
                                     'export-absent', 'export-owner', 'export-owner')):
        output = subprocess.check_output([str(binary), str(scenario)], text=True).strip()
        if scenario:
            assert json.loads(output) == dict(
                ready=False, error=f'Android native worker initialization failed [worker none:0 {code}]')
        else:
            assert output == 'ok'
