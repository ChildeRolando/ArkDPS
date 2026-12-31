"""Exercise the self-owned nested scene on the host, without an Android target."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess

import pytest

from mumu_async import owned_ledger


# Insert scoped observers in a compiler input only. The scene, its arithmetic,
# volatile writes and return value all come from the APK's own C++ source.
_OBSERVER = r"""
#include <iostream>
using U = uint64_t;
struct Visit {
    static inline Visit* active = nullptr;
    static inline unsigned ticket = 0, serial = 0;
    Visit* outer = active;
    const volatile U *ctx, *target;
    unsigned id = ++serial, depth = outer ? outer->depth + 1 : 1;
    Visit(const volatile U* c, const volatile U* t) : ctx(c), target(t) {
        active = this;
        emit(0);
    }
    ~Visit() { emit(1); active = outer; }
    void emit(unsigned phase) {
        // One host thread with local ID 37.
        if (ticket) std::cout << ',';
        std::cout << '[' << ++ticket << ',' << (ctx ? 6 : 7) << ',' << phase << ',' << id
                  << ',' << (outer ? outer->id : 0) << ',' << depth << ",37," << owned_frame();
        if (ctx) {
            for (int i = 0; i < 4; ++i) std::cout << ',' << ctx[i];
            std::cout << ',' << std::int64_t(ctx[4]);
        } else std::cout << ',' << target[0];
        std::cout << ',' << target[1];
        if (ctx && !phase && outer) std::cout << ',' << std::int64_t(outer->ctx[4]);
        std::cout << ']';
    }
};
"""
_MAIN = r"""
int main() {
    std::cout << "{\"records\":[";
    auto hp = owned_scene();
    std::cout << "],\"final_hp\":" << hp << ",\"published\":" << Visit::ticket << '}';
}
"""


@pytest.fixture(scope='module')
def scene(tmp_path_factory):
    source = Path(owned_ledger.__file__).with_name('owned_hp.cpp').read_text(encoding='utf-8')
    assert source.count('EDGE void owned_set(') == source.count('EDGE void owned_apply(') == 1
    setter, apply = source.index('EDGE void owned_set('), source.index('EDGE void owned_apply(')
    start, inner = source.index('{', setter) + 1, source.index('{', apply) + 1
    instrumented = (source[:setter] + _OBSERVER + source[setter:start] + 'Visit v(nullptr, target);'
                    + source[start:inner] + 'Visit v(context, target);' + source[inner:] + _MAIN)
    binary = tmp_path_factory.mktemp('owned-hp') / 'scene.exe'
    subprocess.run(['g++', '-std=c++17', '-O2', '-static', '-Wall', '-Wextra', '-Werror',
                    '-x', 'c++', '-', '-o', str(binary)], input=instrumented, text=True,
                   check=True, timeout=60)
    return json.loads(subprocess.check_output([str(binary)], timeout=10))


def test_owned_cpp_edges_reach_the_production_writer_and_reader(scene):
    original = deepcopy(scene)
    result = owned_ledger.validate(scene)
    assert result['hits'] == [dict(source_uid=10, sequence=2, hp=20),
                              dict(source_uid=11, sequence=1, hp=7)]
    assert result['final_hp'] == scene['final_hp'] == 73
    assert result['total_hp_debit'] == 27 and result['terminal_sequence'] == 3
    assert result['late_live_reads'] == 0
    assert json.loads(json.dumps(result)) == result
    assert scene == original


@pytest.mark.parametrize('fault', ['truncated', 'reordered', 'published', 'final_hp', 'missing_checkpoint'])
def test_reject_broken_input_prefix(scene, fault):
    bad = deepcopy(scene)
    rows = bad['records']
    if fault == 'truncated':
        rows.pop()
    elif fault == 'reordered':
        rows[1], rows[2] = rows[2], rows[1]
    elif fault == 'missing_checkpoint':
        rows[3].pop()
    else:
        bad[fault] += 1
    with pytest.raises(ValueError):
        owned_ledger.validate(bad)


def test_every_observation_is_bound_before_replay(scene, monkeypatch):
    monkeypatch.setattr(owned_ledger, '_replay', lambda _: pytest.fail('invalid edge reached C8'))
    for i, row in enumerate(scene['records']):
        for j in range(len(row)):
            bad = deepcopy(scene)
            bad['records'][i][j] += 1
            with pytest.raises(ValueError):
                owned_ledger.validate(bad)


def test_same_final_hp_cannot_cover_a_changed_writer_or_incomplete_commit(scene, monkeypatch):
    report = owned_ledger._replay(scene['records'])
    for fault in ('amount', 'actor', 'owner', 'open_root', 'terminal'):
        bad = deepcopy(report)
        events = bad['events']
        if fault == 'amount':
            events[0]['amount'] = 1
        elif fault == 'actor':
            events[0]['source_instance_uid'] = 10
        elif fault == 'owner':
            events[-1]['proof']['atomic_hp_commit']['transfers'][0][0] = 2
        elif fault == 'open_root':
            events.pop()
        else:
            bad['terminal_sequence'] += 1
        monkeypatch.setattr(owned_ledger, '_replay', lambda _: bad)
        with pytest.raises(ValueError):
            owned_ledger.validate(scene)
