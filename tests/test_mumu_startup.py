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
    # Simulate the two public loader queries used to authenticate static imports.
    (tmp_path / 'link.h').write_text(r'''
#include <cstddef>
#include <string_view>
#define PT_LOAD 1
struct Segment {unsigned p_type, p_vaddr, p_memsz;};
struct dl_phdr_info {
    const char* dlpi_name;
    unsigned dlpi_addr, dlpi_phnum;
    Segment* dlpi_phdr;
};
extern std::string_view scenario;
inline int dl_iterate_phdr(int (*visit)(dl_phdr_info*,std::size_t,void*),void* ctx) {
    Segment s{PT_LOAD,0,256};
    dl_phdr_info image{"/test/app/libil2cpp.so",4096,1,&s};
    if(scenario=="missing")return 0;
    if(visit(&image,sizeof(image),ctx))return 1;
    return scenario=="duplicate" ? visit(&image,sizeof(image),ctx) : 0;
}
''', encoding='utf8')
    (tmp_path / 'dlfcn.h').write_text(r'''
#include <string_view>
std::string_view scenario;
struct Dl_info { void* dli_fbase; const char* dli_sname; void* dli_saddr; };
inline int dladdr(void* p,Dl_info* info) {
    info->dli_fbase=reinterpret_cast<void*>(scenario=="base"?8192:4096);
    info->dli_sname=scenario=="unnamed"?nullptr:scenario=="alias"?"il2cpp_other":"il2cpp_test";
    info->dli_saddr=scenario=="interior"?reinterpret_cast<void*>(4128):p;
    return scenario!="unknown";
}
''', encoding='utf8')
    program = tmp_path / 'identity.cpp'
    program.write_text(r'''
#include <cassert>
#include "mumu/native/android_module.h"
using namespace arkdps::android;
template<class F> void rejects(F f) {
    try { f(); } catch(const std::runtime_error&) { return; }
    assert(false);
}
int main(int argc,char** argv) {
    scenario=argv[1];
    Import table[]={{"il2cpp_test"},{"il2cpp_optional"},{nullptr}};
    auto* entry=reinterpret_cast<void*>(scenario=="outside"?8192:4132);
    void* addresses[]={entry,nullptr};
    if(scenario=="ok") {
        rejects([&] { bind(table,addresses,1); }); // Count ends before the sentinel.
        rejects([] { exported(library,"il2cpp_test"); });
    }
    try {
        bind(table,addresses,2);
        addresses[0]=nullptr; // The adapter may immediately release its array.
        assert(exported(library,"il2cpp_test")==entry);
        if(scenario=="absent")exported(library,"il2cpp_optional");
        assert(scenario=="ok");
        rejects([] { exported(library,"il2cpp_other"); });
        rejects([] { exported("other.so","il2cpp_test"); });
        rejects([&] { bind(table,addresses,2); });
        assert(exported(library,"il2cpp_test")==entry);
        puts("ok");
    } catch (const std::runtime_error& err) {
        StartupFailure report;
        report.record(StartupPhase::worker,err.what());
        puts(report.reply);
    }
}
''', encoding='utf8')
    binary = tmp_path / 'identity.exe'
    subprocess.run([cxx, '-std=c++17', '-I', str(tmp_path), '-I', str(root), str(program),
                    '-o', str(binary)], check=True)
    # One process per case. A successful bind is immutable for the image lifetime.
    assert subprocess.check_output([str(binary), 'ok'], text=True).strip() == 'ok'
    failures = {'missing': 'image-identity', 'duplicate': 'image-identity', 'absent': 'export-absent'}
    failures.update(dict.fromkeys(('outside', 'unknown', 'base', 'alias', 'unnamed', 'interior'), 'export-owner'))
    for scenario, code in failures.items():
        output = subprocess.check_output([str(binary), scenario], text=True)
        assert json.loads(output) == dict(
            ready=False, error=f'Android native worker initialization failed [worker none:0 {code}]'), scenario
