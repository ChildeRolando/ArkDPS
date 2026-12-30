"""Compile the owned fixture adapter against the real bounded capture engine."""
from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]


def test_owned_plan_exact_fields_and_recovery(tmp_path):
    compiler = shutil.which('g++')
    if compiler is None:
        pytest.skip('The owned capture test requires g++')
    binary = tmp_path / 'owned-plan.exe'
    harness = r"""
#include "owned_plan.h"
#include <cassert>
#include <cstdlib>
#include <memory>
#include <new>

static std::size_t allocations;
void* operator new(std::size_t size) {
    ++allocations;
    if (auto* p = std::malloc(size)) return p;
    throw std::bad_alloc();
}
void* operator new[](std::size_t size) { return ::operator new(size); }
void operator delete(void* p) noexcept { std::free(p); }
void operator delete(void* p, std::size_t) noexcept { std::free(p); }
void operator delete[](void* p) noexcept { std::free(p); }
void operator delete[](void* p, std::size_t) noexcept { std::free(p); }

int main() {
    using U = std::uint64_t;
    const auto plan = std::make_unique<OwnedPlan>();
    assert(plan->valid());
    const auto before = allocations;
    constexpr U n = (U{1} << 32) + 7;
    volatile U quad[] = {n,n+1,n+2,n+3};
    U out[] = {0,0,0,0,91};
    assert(plan->copy(2,1,2,0,quad,out,false));
    for (unsigned i=0; i<4; ++i) quad[i] = ~U{0};
    for (unsigned i=0; i<4; ++i) assert(out[i] == n+i);
    assert(out[4] == 91);

    // Initial and final values must survive nested updates at the same address.
    volatile U pair[] = {n+31,n+32};
    U records[4][3] = {};
    assert(plan->copy(4,0,4,0,pair,records[0],false));
    assert(plan->copy(5,0,5,4,pair,records[1],false));
    ++pair[1];
    assert(plan->copy(5,1,5,4,pair,records[2],false));
    assert(plan->copy(4,1,4,0,pair,records[3],false));
    pair[0] = pair[1] = ~U{0};
    for (unsigned i=0; i<4; ++i) {
        assert(records[i][0] == n+31 && records[i][1] == n+32+(i>=2));
        assert(records[i][2] == 0);
    }

    // Missing evidence and malformed edges may not reuse a prior snapshot.
    assert(!plan->copy(2,0,2,0,quad,out,false));
    assert(!plan->copy(1,1,1,0,quad,out,false));
    assert(!plan->copy(4,2,4,0,pair,out,false));
    assert(!plan->copy(4,0,0,0,pair,out,false));
    assert(!plan->copy(4,0,4,3,pair,out,false));
    assert(!plan->copy(5,0,5,0,pair,out,false));
    assert(!plan->copy(5,1,5,5,pair,out,false));
    assert(!plan->copy(5,1,5,6,pair,out,false));
    assert(!plan->copy(5,1,5,4,nullptr,out,false));
    assert(!plan->copy(5,1,5,4,pair,nullptr,false));
    assert(!plan->copy(4,0,4,0,out,out+1,false));
    assert(!plan->copy(2,1,2,0,quad,out,true));
    for (unsigned i=0; i<4; ++i) assert(out[i] == n+i);

    // The header uses -fno-access-control only in this host test. Inject
    // separately valid plans whose lengths exceed or undershoot the fixture ABI.
    using Hp = OwnedPlan::Hp;
    volatile U context[] = {10,510,1,20,0,88};
    U check[] = {77,77,77,77,77,77};
    auto& shape = plan->apply_;
    shape.max_bytes = shape.fields[0].bytes = 6*sizeof(U);
    assert(arkdps::capture::validate_plan(shape) == arkdps::capture::Error::ok);
    assert(!plan->hp(Hp::modifier,0,1,0,context,check,false));
    shape.fields[0].bytes = 5*sizeof(U);
    shape.fields[1].bytes = 4*sizeof(U);
    assert(arkdps::capture::validate_plan(shape) == arkdps::capture::Error::ok);
    assert(!plan->hp(Hp::modifier,1,1,0,context,check,false));
    shape.max_bytes = shape.fields[1].bytes = 5*sizeof(U);
    shape.fields[1].offset = sizeof(U);
    assert(!plan->hp(Hp::modifier,1,1,0,context,check,false));
    shape.fields[1].offset = 0;
    for (auto word : check) assert(word == 77);
    assert(plan->hp(Hp::modifier,0,1,0,context,check,false));
    assert(check[3] == 20 && check[4] == 0 && check[5] == 77);
    context[4] = U{0}-20;
    assert(!plan->hp(Hp::parent_delta,0,3,1,context+4,check,true));
    assert(check[0] == 10);
    assert(plan->hp(Hp::parent_delta,0,3,1,context+4,check,false));
    assert(check[0] == U{0}-20 && check[1] == 510);

    // Alternate a rejected read and an actual read with the same labels.
    for (U i=1; i<=1024; ++i) {
        pair[0] = i;
        pair[1] = i+1;
        U result[] = {44,55,66};
        assert(!plan->copy(5,1,i+1,i,pair,result,true));
        assert(result[0] == 44 && result[1] == 55 && result[2] == 66);
        assert(plan->copy(5,1,i+1,i,pair,result,false));
        assert(result[0] == i && result[1] == i+1 && result[2] == 66);
    }
    assert(plan->copy(2,1,2,0,quad,out,false));
    for (unsigned i=0; i<4; ++i) assert(out[i] == ~U{0});
    assert(out[4] == 91 && allocations == before);
}
"""
    build = subprocess.run(
        [compiler, '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror', '-fno-access-control',
         '-Itests/mumu_async',
         'native_pc/native_event_runtime/native_capture.cpp', '-x', 'c++', '-', '-o', str(binary)],
        cwd=ROOT, input=harness, capture_output=True, text=True, timeout=45)
    assert build.returncode == 0, build.stderr
    result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
