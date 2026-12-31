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
