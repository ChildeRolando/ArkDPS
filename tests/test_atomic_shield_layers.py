"""Independent observed-layer receipts, never whole-target zero/coverage."""
import json
from pathlib import Path
import subprocess
import shutil

import pytest

from atomic_hp import atomic_settlement_resolutions

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def produced():
    result = subprocess.run(
        ["node", "tests/event_probe_atomic_shield_layers_fixture.js"], cwd=ROOT,
        capture_output=True, text=True, encoding="utf-8", timeout=60, check=True,
    )
    return json.loads(result.stdout)


@pytest.mark.parametrize("platform", ["native_pc", "mumu"])
def test_positive_layers_are_owned_scalars(produced, platform):
    receipt = produced[f"{platform}:positive"]["parent"]
    assert receipt["issue"] is None
    assert receipt["debit"] == 10
    layer, = receipt["layers"]
    assert set(layer) == {"version", "layer_id", "buff_uid", "buff_key", "entry_order",
                          "exit_order", "before", "after", "absorbed", "incoming"}
    assert layer == dict(version=1, layer_id=layer["layer_id"], buff_uid=700,
                         buff_key="fixture_shield", entry_order=1, exit_order=2,
                         before=50, after=40, absorbed=10, incoming=40)
    assert produced[f"{platform}:partial"]["parent"]["layers"] == receipt["layers"]
    full, = produced[f"{platform}:full"]["parent"]["layers"]
    assert full["incoming"] == full["absorbed"] == 40
    assert full["after"] == 10
    assert produced[f"{platform}:zero"]["parent"]["layers"] is None
    assert produced[f"{platform}:no_callback"]["parent"]["layers"] is None
    first, second = produced[f"{platform}:two_layers"]["parent"]["layers"]
    assert first["layer_id"] != second["layer_id"]
    assert first["buff_uid"] != second["buff_uid"]
    assert first["absorbed"] + second["absorbed"] == 15


@pytest.mark.parametrize("platform", ["native_pc", "mumu"])
def test_nonoverlapping_same_layer_is_continuous_and_ordered(produced, platform):
    layers = produced[f"{platform}:continuous"]["parent"]["layers"]
    assert len(layers) == 2
    assert layers[0]["layer_id"] == layers[1]["layer_id"]
    assert layers[0]["after"] == layers[1]["before"]
    assert layers[0]["entry_order"] < layers[0]["exit_order"] < layers[1]["entry_order"] < layers[1]["exit_order"]
    assert sum(layer["absorbed"] for layer in layers) == 15


@pytest.mark.parametrize("platform", ["native_pc", "mumu"])
def test_parent_modifier_callback_during_same_target_child_keeps_parent_owner(produced, platform):
    case = produced[f"{platform}:parent_during_child"]
    assert case["parent"]["layers"][0]["absorbed"] == 10
    assert case["parent"]["debit"] == 10
    assert case["child"]["layers"] is None
    assert case["child"]["debit"] == 0


@pytest.mark.parametrize("platform", ["native_pc", "mumu"])
@pytest.mark.parametrize("mode", ["overlap", "cross_thread", "identity_uid", "modifier_source",
                                  "modifier_target_uid", "modifier_type", "blackboard_pointer",
                                  "buff_key", "gain", "cancel", "reuse", "discontinuity", "later_gain"])
def test_ambiguous_or_changed_layer_is_unknown(produced, platform, mode):
    case = produced[f"{platform}:{mode}"]
    assert case["parent"]["layers"] is None
    assert case["parent"]["issue"]
    if mode == "cross_thread":
        assert case["child"]["layers"] is None
        assert case["child"]["issue"]


@pytest.mark.parametrize("mode", ["positive", "partial", "full", "continuous", "parent_during_child", "missing_uid", "buff_class", "modifier_amount"])
def test_own_callback_capture_does_not_read_live_memory(produced, mode):
    case = produced[f"owned:{mode}"]
    assert case["replay"]["late_live_reads"] == 0
    assert all(case["replay"]["complete"])
    assert all(case["replay"]["parent_complete"])
    if mode in {"missing_uid", "buff_class", "modifier_amount"}:
        assert case["parent"]["layers"] is None
        assert case["parent"]["debit"] == 10
    else:
        assert case["parent"]["layers"] == produced[f"native_pc:{mode}"]["parent"]["layers"]


def test_v7_shadow_does_not_create_new_component_state(produced):
    assert produced["legacy"]["parent"]["layers"] is None
    assert produced["legacy"]["parent"]["count"] == 0
    assert produced["legacy"]["parent"]["debit"] == 10
    assert produced["legacy"]["parent"]["component_state"] is False


def test_8192_receipt_capacity_bounds_auxiliary_state_and_returns_detached_copies(produced):
    case = produced["capacity"]
    assert case["before"] == dict(layers=8192, count=8192, absorbed=8192, last_order=16384)
    assert case["detached"] is True
    assert case["after"]["layers"] is None
    assert case["after"]["count"] == 8192
    assert case["after"]["issue"] == "shield_component_capacity"


@pytest.fixture(scope="module")
def budgets():
    script = "const {budget}=require('./tests/event_probe_atomic_shield_layers_fixture.js');process.stdout.write(JSON.stringify([budget(),budget({unicode:true})]));"
    result = subprocess.run(["node", "-e", script], cwd=ROOT, capture_output=True,
                            text=True, encoding="utf-8", timeout=60, check=True)
    return json.loads(result.stdout)


def test_full_root_with_8192_layers_fits_and_consumes_without_replaying_hp(budgets):
    report = budgets[0]
    assert report["mark"]["error"] is None
    hp, components = atomic_settlement_resolutions(report["events"], 8, 4)
    assert list(hp.values()) == [5]
    component, = components.values()
    assert component.nominal == 10000
    assert component.shield == 8192
    assert component.shield_total_known is False
    body = report["events"][-1]["proof"]["atomic_hp_commit"]
    assert len(body["components"][0]["shield_layers"]) == 8192
    assert body["component_omitted"] == 0
    assert len(json.dumps(report["events"][-1], ensure_ascii=False, separators=(",", ":")).encode("utf-8")) < 2 * 1024 * 1024
    assert report["publication"] == dict(stable=True, canonical=True, frozen=True, capability=4,
                                          bounded_read_version=1, acknowledged=2, retained=0, error=None)


def test_utf8_component_budget_omits_only_fact_and_preserves_hp(budgets):
    report = budgets[1]
    assert report["mark"]["error"] is None
    hp, components = atomic_settlement_resolutions(report["events"], 8, 4)
    assert list(hp.values()) == [5]
    assert not components
    body = report["events"][-1]["proof"]["atomic_hp_commit"]
    assert body["complete"] is True
    assert body["components"] == []
    assert body["component_omitted"] == 1
    assert report["publication"] == budgets[0]["publication"]


@pytest.mark.parametrize("mode,hp,heal,rebase", [("heal", 100, 100, 0), ("rebase", 30, 0, -50)])
def test_own_return_cannot_claim_alive_after_heal_or_maxhp_rebase(mode, hp, heal, rebase):
    script = "const {terminalTransition}=require('./tests/event_probe_atomic_shield_layers_fixture.js');process.stdout.write(JSON.stringify(terminalTransition(process.argv[1])));"
    result = subprocess.run(["node", "-e", script, mode], cwd=ROOT, capture_output=True,
                            text=True, encoding="utf-8", timeout=60, check=True)
    report = json.loads(result.stdout)
    assert report["mark"]["error"] is None
    resolved, components = atomic_settlement_resolutions(report["events"], 8, 4)
    assert list(resolved.values()) == [hp]
    component, = components.values()
    assert component.terminal is None
    assert component.nominal == 150
    assert component.shield == 10
    body = report["events"][-1]["proof"]["atomic_hp_commit"]
    assert body["targets"][0]["total_hp_heal"] == heal
    assert body["targets"][0]["total_maxhp_rebase"] == rebase


def test_native_capture_rejects_same_count_blackboard_array_replacement(tmp_path):
    clang = Path("C:/Program Files/AMD/ROCm/6.2/bin/clang++.exe")
    compiler = ([str(clang), "--target=x86_64-w64-windows-gnu", "--sysroot=C:/msys64/ucrt64",
                 "-fuse-ld=lld", "--rtlib=libgcc"] if clang.is_file() else
                [shutil.which("g++")] if shutil.which("g++") else None)
    if compiler is None:
        pytest.skip("owned native capture test requires g++")
    # Supply the adapter's unconfigured cold-source state for this isolated
    # array-guard geometry check; the full installed-plan suite owns setup.
    script = "const fs=require('fs'),vm=require('vm'),c=vm.createContext({nativeSourceReferenceMetadata:null,captureAbi:'win64-gp'});const t=fs.readFileSync('event_probe_native_pc.js','utf8');vm.runInContext(t.slice(t.indexOf('function nativeCapturePlan(')),c);const p=c.nativeCapturePlan('BlockDamage._AssignDynamicVar',{toString:()=> '0x1'},{clock:{toString:()=> '0x15000'},string_class:'0x13000',classes:{},immutable_class_parents:true});process.stdout.write(JSON.stringify(p.fields.filter(f=>f.phase==='entry'&&(f.guard_id===2||f.guard_id===3))));"
    fields = json.loads(subprocess.run(["node", "-e", script], cwd=ROOT, capture_output=True,
                                      text=True, encoding="utf-8", check=True, timeout=30).stdout)
    assert len(fields) == 5
    assert [field["guard_id"] for field in fields] == [3, 2, 2, 2, 3]
    lines = ["void load_shield_plan(HookCapturePlan& p) {",
             "p.schema_version=1;p.max_bytes=131072;p.max_reads=4096;p.arg_count=5;p.arg_mask=22;",
             "p.field_count=5;"]
    for index, field in enumerate(fields):
        for key, value in field.items():
            if key in {"name", "role"}:
                continue
            if key == "pointer_offsets":
                lines.append(f"p.fields[{index}].depth={len(value)};")
                lines.extend(f"p.fields[{index}].pointer_offsets[{i}]={offset};" for i, offset in enumerate(value))
                continue
            if key == "field_id":
                key = "id"
            elif key == "guard_side":
                key, value = "guard", f"Guard::{value}"
            elif key in {"phase", "root", "kind"}:
                value = f"{dict(phase='Phase',root='Root',kind='Kind')[key]}::{value}"
            elif key == "stop_utf16_literal":
                assert value == "dynamic"
                key, value = "stop_at_dynamic", "true"
            elif isinstance(value, bool):
                value = str(value).lower()
            lines.append(f"p.fields[{index}].{key}={value};")
        lines.append(f"p.fields[{index}].role={index+1};")
    lines.append("}")
    (tmp_path / "shield_plan_fixture.inc").write_text("\n".join(lines), encoding="utf-8")
    source = ROOT / "native_pc/native_event_runtime"
    binary = tmp_path / "owned-shield-capture.exe"
    build = subprocess.run([*compiler, "-std=c++17", "-static", "-pthread", "-O2", "-Wall", "-Wextra", "-Werror",
                            "-I", str(source), "-I", str(tmp_path), str(ROOT / "tests/native_shield_capture_owned.cpp"),
                            str(source / "native_capture.cpp"), "-o", str(binary)],
                           capture_output=True, text=True, timeout=60)
    assert build.returncode == 0, build.stdout + build.stderr
    run = subprocess.run([str(binary)], capture_output=True, text=True, timeout=10)
    assert run.returncode == 0, run.stdout + run.stderr
    assert "same-count array replacement rejected" in run.stdout


def test_heal_after_child_return_keeps_that_childs_owned_closing_fact():
    script = "const {terminalTransition}=require('./tests/event_probe_atomic_shield_layers_fixture.js');process.stdout.write(JSON.stringify(terminalTransition('heal_after_child')));"
    result = subprocess.run(["node", "-e", script], cwd=ROOT, capture_output=True,
                            text=True, encoding="utf-8", timeout=60, check=True)
    report = json.loads(result.stdout)
    hp, components = atomic_settlement_resolutions(report["events"], 8, 4)
    child = next(hit for hit in report["events"] if hit.get("source_character_uid") == 101)
    assert hp[child["sequence"]] == 30
    fact = components[child["sequence"]]
    assert fact.terminal == "alive"
    assert fact.nominal == 50
    assert fact.shield == 10
