"""Bounded failure diagnostics over actual engine + isolated actual server code.

Uses existing offline QuickJS objects. Builds only an owned test executable;
never loads a DLL into another process or runs detours/game/UI.
"""
from pathlib import Path
import argparse
import hashlib
import json
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--dependencies', type=Path, required=True)
    parser.add_argument('--compiler', default='D:/msys64/ucrt64/bin/g++.exe')
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    deps = args.dependencies.resolve()
    digest = lambda path: hashlib.sha256(path.read_bytes()).hexdigest()
    native = ROOT / 'native_pc/native_event_runtime'
    tracked = [native / 'engine.cpp', native / 'server.cpp', *sorted(native.glob('*.h'))]
    tracked += [Path(__file__), ROOT/'tests/native_runtime_failure_owned.cpp']
    hashes = {str(p.relative_to(ROOT)): digest(p) for p in tracked}

    def command_run(command, name, timeout=120):
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, encoding='utf8', timeout=timeout)
        (output/(name+'.log')).write_text(result.stdout+result.stderr, encoding='utf8')
        assert result.returncode == 0, (name, result.returncode, result.stderr[-2000:])
        return result.stdout

    binary = output/'native-runtime-failure.exe'
    command = [args.compiler, '-std=c++17', '-static', '-O2', '-pthread', '-Wall', '-Wextra', '-Werror',
               '-Wno-unused-function', '-I', str(ROOT/'native_pc/native_event_runtime'), '-isystem', str(deps),
               str(ROOT/'tests/native_runtime_failure_owned.cpp'), str(ROOT/'native_pc/native_event_runtime/native_capture.cpp'),
               *[str(deps/name) for name in ['quickjs.o', 'dtoa.o', 'libregexp.o', 'libunicode.o', 'cutils.o']],
               '-lpsapi', '-o', str(binary)]
    command_run(command, 'build')
    cases = []
    for mode in ['normal', 'js', 'json', 'ingress']:
        cases.append(json.loads(command_run([str(binary), mode], mode, 15)))

    # Execute the actual server filter and exact error-envelope sidecar block.
    # The legacy generic output is retained as RED evidence: this proves a
    # diagnostic loss, not which branch the user's incident actually entered.
    server = (ROOT/'native_pc/native_event_runtime/server.cpp').read_text(encoding='utf8')
    start = server.index('std::string safe_diagnostic(')
    function = server[start:server.index('\nDWORD WINAPI worker(', start)]
    start = server.index('                Json response{{"id", id}, {"error", diagnostic}};')
    block = server[start:server.index('                write_line(pipe.value, response);', start)]
    fixture = '#include <algorithm>\n#include <cstdint>\n#include <string>\n#include <vector>\n#include <regex>\n#include <iostream>\n#include <cassert>\n#include "json.hpp"\nusing Json=nlohmann::json;\n'
    fixture += function + '\nnamespace arkdps {\n'
    fixture += 'std::string queue_failure_diagnostic(){return "null";}\nstd::string publication_failure_diagnostic(){return "null";}\n'
    fixture += 'std::string runtime_failure_diagnostic(){return R"('+json.dumps(cases[2]['runtime_failure'])+')";}\n}\n'
    fixture += 'Json response_for(bool authenticated,bool initialized){unsigned id=1;std::string diagnostic="safe";\n'+block+'return response;}\n'
    fixture += r'''
int main(){
 const auto legacy=safe_diagnostic("[json.exception.type_error.302] PRIVATE_PLAYER_SECRET", "mark");
 assert(legacy=="native runtime mark failed; error_type=std::exception");
 assert(!response_for(false,true).contains("runtime_failure"));
 assert(!response_for(true,false).contains("runtime_failure"));
 const auto reply=response_for(true,true);
 assert(reply.at("runtime_failure").at("cause")==2);
 assert(reply.at("runtime_failure").at("json_exception_id")==302);
 assert(reply.dump().find("PRIVATE")==std::string::npos);
 std::cout<<Json({{"legacy_loss_reproduced",true},{"authenticated_sidecar",reply},{"pass",true}}).dump()<<'\n';
}
'''
    source = output/'server-whitebox.cpp'
    source.write_text(fixture, encoding='utf8')
    server_binary = output/'server-whitebox.exe'
    command_run([args.compiler, '-std=c++17', '-static', '-O2', '-Wall', '-Wextra', '-Werror',
                 '-isystem', str(deps), str(source), '-o', str(server_binary)], 'server-build')
    whitebox = json.loads(command_run([str(server_binary)], 'server-whitebox', 15))
    assert hashes == {str(p.relative_to(ROOT)): digest(p) for p in tracked}, 'source drift'
    receipt = dict(passed=True, source_sha256=hashes, command=command,
                   dependency_sha256={p.name:digest(p) for p in sorted(deps.iterdir()) if p.is_file()},
                   binary_sha256=digest(binary), cases=cases, server_whitebox=whitebox,
                   server_extracted_function_sha256=hashlib.sha256(function.encode()).hexdigest(),
                   server_extracted_envelope_sha256=hashlib.sha256(block.encode()).hexdigest(),
                   scope='actual engine drain/prepare/finalize over held bytes + actual server filter/envelope whitebox',
                   excluded=['game', 'detours', 'IPC', 'business statistics equivalence', 'FPS', 'incident root cause'])
    (output/'receipt.json').write_text(json.dumps(receipt, indent=2), encoding='utf8')
    print('PASS_NATIVE_RUNTIME_FAILURE', output/'receipt.json')


if __name__ == '__main__':
    main()
