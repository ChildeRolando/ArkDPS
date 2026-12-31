"""Build the self-owned single-scene QuickJS program. Only the builder reads files."""
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from event_probe import assemble_probe_source


def _part(name, start, end):
    """Select fixture definitions without their CommonJS imports or CLI runners."""
    source = (ROOT / 'tests' / name).read_text(encoding='utf-8')
    if source.count(start) != 1 or source.count(end) != 1:
        raise ValueError(f'fixture boundaries changed in {name}')
    return source[source.index(start):source.index(end, source.index(start))]


def _once(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f'fixture adapter changed near {old}')
    return text.replace(old, new)


def bundle():
    """Install replayOwnedHp(rows) in a fresh VM with host global __ownedEval."""
    writer = assemble_probe_source('native_pc', directory=ROOT)
    if writer.audit().get('settlement_writer') != 'ledger':
        raise ValueError('the current PC ledger writer is required')
    fixture = _part('native_pc_frida_probe_fixture.js', 'const pcDirectReadOracle=', 'module.exports =')
    # All subsequent scope, plan and callback assignments must reach the same
    # global object as the host's global-mode JS_Eval.
    fixture = _once(fixture, 'const context = {', 'let context = {')
    fixture = _once(fixture, 'vm.createContext(context);', 'context = Object.assign(globalThis, context);')
    fields = _part('native_pc_owned_field_fixture.js', 'function ownedFields(', 'module.exports=')
    for file in ('bridge.js', 'cold_plan.js'):
        path = 'native_pc/native_event_runtime/' + file
        fields = _once(fields, f"fs.readFileSync('{path}','utf8')",
                       json.dumps((ROOT / path).read_text(encoding='utf-8')))
    # Keep production JS byte-for-byte equal to the normalized PC assembly.
    # Only the offline harness, its VM adapter and the fixed assets are linked.
    return '\n'.join([
        "(function () { 'use strict';",
        (HERE / 'worker_context.js').read_text(encoding='utf-8'),
        'const loadProbeSource = () => ' + json.dumps(writer.source) + ';',
        fixture,
        _part('native_pc_autochess_context_fixture.js', 'function world(', 'module.exports='),
        _part('event_probe_atomic_ledger_fixture.js', 'const fixed=', 'function settlements('),
        fields,
        _part('interleaved_parent_owned_callbacks.js', 'function install(', 'module.exports='),
        _part('mumu_async/owned_ledger.js', 'function replay(', 'process.stdout.write('),
        '})();',
    ])
