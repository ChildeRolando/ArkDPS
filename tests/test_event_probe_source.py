"""Source composition preserves old wire behavior and records host-owned bytes."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest
import mumu_arm64_fakes as arm

from connection import VersionStatus
from event_observer import FridaEventObserver, NativePcFridaObserver, ObserverStatus
from event_probe import assemble_probe_source
from native_pc.probe_native_pc import BILIBILI_2801_BUILD_ID, BUILD_ID, PC_2801_BUILD_ID

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("platform,adapter", [
    ("mumu_v7_archive", "event_probe_android2791.js"), ("mumu", "event_probe_native_pc.js"),
    ("native_pc", "event_probe_native_pc.js")])
def test_source_composition_and_component_hashes_bind_the_same_bytes(platform, adapter, tmp_path):
    where = "mumu/" if platform == "mumu_v7_archive" else ""
    context = where + "event_probe_autochess.js"
    store = where + "event_probe_store.js"
    runtime = where + "event_probe_runtime.js"
    for name in (store, context, adapter, runtime):
        # Production checkout/package may contain CRLF. Compilation matches
        # the existing read_text boundary; file hashes still bind raw bytes.
        raw = (ROOT / name).read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_bytes(raw)
    assembled = assemble_probe_source(platform, directory=tmp_path)
    manifest = assembled.audit()
    if platform == "native_pc":
        assert manifest["assembly_version"] == 5 and manifest["settlement_writer"] == "ledger"
    elif platform == "mumu":
        assert manifest["assembly_version"] == 6 and manifest["settlement_writer"] == "ledger"
    else:
        assert manifest["assembly_version"] == 3 and "settlement_writer" not in manifest
    assert not any(key.startswith("legacy_") for key in manifest)
    assert manifest["adapter_file"] == adapter
    assert manifest["runtime_file"] == runtime
    assert manifest["context_file"] == context
    assert manifest["store_file"] == store
    for key, name in (("store", store), ("context", context), ("adapter", adapter),
                      ("runtime", runtime)):
        raw = (tmp_path / name).read_bytes()
        assert manifest[key + "_sha256"] == hashlib.sha256(raw).hexdigest()
        normalized = raw.decode().replace("\r\n", "\n")
        assert manifest[key + "_source_sha256"] == hashlib.sha256(normalized.encode()).hexdigest()
    expected = "\n".join((tmp_path / name).read_text(encoding="utf-8")
                         for name in (store, context, adapter, runtime))
    assert assembled.source == expected
    assert manifest["assembled_sha256"] == hashlib.sha256(expected.encode()).hexdigest()


@pytest.mark.parametrize("platform", ["mumu_v7_archive", "mumu", "native_pc"])
def test_fixture_loads_exact_host_assembled_source(platform, tmp_path):
    assembled = assemble_probe_source(platform)
    # The Node harness expects flat, explicit inputs, even when a separate
    # archived producer is selected for the frozen v7 wire objects below.
    for name in (assembled.adapter_file, assembled.context_file, assembled.store_file, assembled.runtime_file):
        (tmp_path / Path(name).name).write_bytes((ROOT / name).read_bytes())
    code = """const {loadProbeSource}=require('./tests/native_pc_frida_probe_fixture.js');
      const crypto=require('node:crypto');
      process.stdout.write(crypto.createHash('sha256').update(loadProbeSource(process.argv[1],false,
        process.argv[2] !== 'mumu_v7_archive')).digest('hex'));"""
    result = subprocess.run(["node", "-e", code, str(tmp_path / assembled.adapter_file), platform],
                            cwd=ROOT, text=True, capture_output=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert result.stdout == assembled.assembled_sha256


def test_missing_or_wrong_source_format_cannot_fall_back_to_a_different_probe(tmp_path):
    with pytest.raises(ValueError, match="platform"):
        assemble_probe_source("producer-selected-fallback")
    with pytest.raises(FileNotFoundError):
        assemble_probe_source("native_pc", directory=tmp_path)
    (tmp_path / "event_probe_native_pc.js").write_text("// old standalone script")
    (tmp_path / "event_probe_runtime.js").write_text("// shared")
    with pytest.raises(ValueError, match="format"):
        assemble_probe_source("native_pc", directory=tmp_path)


def test_source_reader_assembles_exact_verified_snapshot_without_disk_rereads(tmp_path):
    expected = assemble_probe_source('native_pc')
    names = (expected.adapter_file, expected.runtime_file, expected.context_file, expected.store_file)
    snapshot = {tmp_path / name: (ROOT / name).read_bytes() for name in names}
    calls = []

    def read(path):
        calls.append(path)
        return snapshot[path]

    # The directory is deliberately empty: a path cache followed by another
    # disk read would fail instead of composing the admitted bytes.
    actual = assemble_probe_source('native_pc', directory=tmp_path, read_file=read)
    assert actual == expected
    assert calls == [tmp_path / name for name in names]
    with pytest.raises(TypeError, match='immutable bytes'):
        assemble_probe_source('native_pc', directory=tmp_path,
                              read_file=lambda path: bytearray(snapshot[path]))



def test_store_is_read_once_and_hashes_the_exact_admitted_snapshot(tmp_path):
    expected = assemble_probe_source('native_pc')
    names = (expected.adapter_file, expected.runtime_file, expected.context_file, expected.store_file)
    snapshot = {name: (ROOT / name).read_bytes() for name in names}
    counts = {name: 0 for name in names}
    def read(path):
        counts[path.name] += 1
        if counts[path.name] != 1:
            raise AssertionError('source was reread after admission')
        return snapshot[path.name]
    actual = assemble_probe_source('native_pc', directory=tmp_path, read_file=read)
    assert actual == expected and set(counts.values()) == {1}
    changed = dict(snapshot)
    changed[expected.store_file] += b'\n// changed store source\n'
    tampered = assemble_probe_source('native_pc', directory=tmp_path,
                                    read_file=lambda path: changed[path.name])
    assert tampered.store_sha256 != expected.store_sha256
    assert tampered.store_source_sha256 != expected.store_source_sha256
    assert tampered.assembled_sha256 != expected.assembled_sha256
    assert tampered.adapter_sha256 == expected.adapter_sha256
    assert tampered.runtime_sha256 == expected.runtime_sha256
    assert tampered.context_sha256 == expected.context_sha256


def test_missing_store_cannot_fall_back_to_the_old_three_part_assembly(tmp_path):
    expected = assemble_probe_source('native_pc')
    for name in (expected.adapter_file, expected.runtime_file, expected.context_file):
        (tmp_path / name).write_bytes((ROOT / name).read_bytes())
    with pytest.raises(FileNotFoundError, match='event_probe_store'):
        assemble_probe_source('native_pc', directory=tmp_path)


def test_amount_skill_and_settlement_logic_has_one_shared_owner():
    common = (ROOT / "event_probe_runtime.js").read_text(encoding="utf-8")
    assert not (ROOT / 'event_probe_legacy.js').exists()
    legacy = subprocess.check_output([
        'node', '-e', "process.stdout.write(require('./tests/legacy_probe_inputs').archivedProbe('event_probe_legacy.js'))"
    ], cwd=ROOT, encoding='utf-8')
    assert legacy.count('function settleDamage(') == 1 and 'function settleDamage(' not in common
    oracle = (ROOT / "tests/native_pc_frida_probe_fixture.js").read_text(encoding="utf-8")
    for name in ("record", "registerLedgerHit", "skillIdentity", "recordHpContext",
                 "markEvents", "readEvents", "ackEvents", "installEnemyStateHooks"):
        signature = "function " + name + "("
        assert (common + oracle).count(signature) == 1
        assert (signature in oracle) == (name in ("markEvents", "readEvents"))
        assert "function " + name + "(" not in legacy
        for adapter in ("event_probe_android2791.js", "event_probe_native_pc.js"):
            assert "function " + name + "(" not in (ROOT / adapter).read_text(encoding="utf-8")
    for adapter in ("event_probe_android2791.js", "event_probe_native_pc.js"):
        source = (ROOT / adapter).read_text(encoding="utf-8")
        assert 'function settleDamage(' not in source
        for event_field in ("settlement_complete", "skill_start", "shield_absorbed", "mitigation_before"):
            assert event_field not in source


def test_ledger_is_a_complete_four_module_program_without_the_old_writer(tmp_path):
    full = assemble_probe_source('native_pc')
    for name in (full.adapter_file, full.runtime_file, full.context_file, full.store_file):
        (tmp_path / name).write_bytes((ROOT / name).read_bytes())
    assembled = assemble_probe_source('native_pc', directory=tmp_path)
    manifest = assembled.audit()
    assert manifest['settlement_writer'] == 'ledger'
    assert not any(key.startswith('legacy_') for key in manifest)
    assert assembled == full
    assert 'function settleDamage(' not in assembled.source
    assert assembled.source.count('function registerLedgerHit(') == 1
    code = """const {loadProbeSource}=require('./tests/native_pc_frida_probe_fixture.js');
      const crypto=require('node:crypto');
      process.stdout.write(crypto.createHash('sha256').update(loadProbeSource(process.argv[1],false,true)).digest('hex'));"""
    assert subprocess.check_output(['node', '-e', code, str(tmp_path / full.adapter_file)],
                                   cwd=ROOT, text=True, timeout=30) == assembled.assembled_sha256
    # Neither a stray v4 extension nor a caller switch may select a writer.
    (tmp_path / 'event_probe_legacy.js').write_bytes(b'not the legacy module')
    assert assemble_probe_source('native_pc', directory=tmp_path) == assembled
    with pytest.raises(TypeError, match='ledger_only'):
        assemble_probe_source('mumu', ledger_only=True)
    with pytest.raises(TypeError, match='ledger_only'):
        assemble_probe_source('native_pc', ledger_only=1)
    with pytest.raises(TypeError, match='ledger_only'):
        assemble_probe_source('native_pc', ledger_only=False)


@pytest.mark.parametrize(("platform", "source_build"), [
    ("mumu", None),
    ("native_pc", BUILD_ID),
    ("native_pc", PC_2801_BUILD_ID),
    ("native_pc", BILIBILI_2801_BUILD_ID),
])
@pytest.mark.parametrize("load_failure", [False, True])
def test_submitted_source_manifest_survives_ready_or_load_failure(monkeypatch, tmp_path, platform, source_build, load_failure):
    from pc_frida_fakes import FridaCore
    if platform == "native_pc":
        core = FridaCore(tmp_path, monkeypatch)
    from mumu import cloak as process_cloak
    loaded = []
    class Script:
        is_destroyed = False
        def on(self, _event, callback):
            self.notify = callback
        def load(self):
            if load_failure:
                raise RuntimeError("owned synthetic load failure")
            self.notify({"type": "send", "payload": {
                "ready": True, "frida_capture": 1, "pid": 123, "arch": "x64" if platform == "native_pc" else "arm64", "probe_source": {"submitted_sha256": "producer-forgery"},
                "assembled_sha256": "producer-forgery", **(arm.ready() if platform == "mumu" else {})}}, None)
        @property
        def exports_sync(self):
            return SimpleNamespace(stop=lambda: arm.stopped() if platform == 'mumu' else None)
        def unload(self):
            self.is_destroyed = True
        def eternalize(self):
            self.is_destroyed = True
    class CloakScript:
        is_destroyed = False
        def on(self, _event, callback):
            self.notify = callback
        def load(self):
            pass
        @property
        def exports_sync(self):
            return SimpleNamespace(status=lambda: dict(kind=process_cloak.KIND, installed=True,
                                                       already=False, cloaked=12))
        def eternalize(self):
            self.is_destroyed = True
        def unload(self):
            self.is_destroyed = True
    class Session:
        is_detached = False
        def on(self, *_args):
            pass
        def create_script(self, source):
            if platform == "native_pc":
                core.check_script(source)
                loaded.append(json.loads(observer._config.read_text(encoding="utf-8"))["source"])
            elif source == process_cloak.source():
                return CloakScript()
            else:
                loaded.append(source)
            return Script()
        def detach(self):
            self.is_detached = True
    session = Session()
    device = SimpleNamespace(attach=lambda *_args, **_kwargs: session)
    monkeypatch.setitem(sys.modules, "frida", SimpleNamespace(
        __version__="17.26.1", get_local_device=lambda: device,
        get_device_manager=lambda: SimpleNamespace(add_remote_device=lambda _: device)))
    monkeypatch.setenv("ARKDPS_TRACE_HP_CONTEXT", "1")
    monkeypatch.setenv("ARKDPS_COALESCE_ENEMY_HP", "0")
    collector = SimpleNamespace(diagnostics=SimpleNamespace(
        connection_ok=True, version_status=VersionStatus.COMPATIBLE, version_actual=source_build),
        process=SimpleNamespace(pid=123, process_instance=(123, 456), process_alive=lambda: True, observer_boot_ready=lambda: True),
        core=SimpleNamespace(mc=SimpleNamespace(pid=123)))
    if platform == 'mumu':
        arm.install(monkeypatch, collector)
    observer = core.bind(NativePcFridaObserver(collector)) if platform == "native_pc" else FridaEventObserver(collector, "owned")
    if load_failure:
        with pytest.raises(RuntimeError, match="owned synthetic load failure"):
            observer.start()
        assert observer.status == ObserverStatus.FAILED
        assert observer.session is observer.script is None
        if platform == 'mumu':
            assert observer.cloak is None
    else:
        observer.start()
        assert observer.status == ObserverStatus.READY
    manifest = observer.probe_modes["probe_source"]
    assembled = assemble_probe_source(platform)
    assert {key: manifest[key] for key in assembled.audit()} == assembled.audit()
    if platform == "native_pc":
        assert 'globalThis.arkdpsTraceHpContext = true;' in loaded[0]
        assert 'globalThis.arkdpsCoalesceEnemyHp = false;' not in loaded[0]
    else:
        assert '"trace":true' in loaded[0] and 'arkdpsCoalesceEnemyHp' not in loaded[0]
        assert "new CModule(" in loaded[0] and "function registerLedgerHit(" not in loaded[0]
        assert collector.core.mc.staged == set()
        assert manifest['native_sha256'] == 'a' * 64
    layout_prefix = 'globalThis.arkdpsNativePcEventLayout = '
    layouts = [json.loads(line[len(layout_prefix):-1]) for line in loaded[0].splitlines()
               if line.startswith(layout_prefix)]
    assert layouts == ([dict(characterData=0x558, enemyTile=0x398, battleControllerFieldCount=529,
                             autoChessGameManagerFieldCount=151)]
                       if source_build in (PC_2801_BUILD_ID, BILIBILI_2801_BUILD_ID) else [])
    assert manifest["submitted_sha256"] == hashlib.sha256(loaded[0].encode()).hexdigest()
    assert manifest["submitted_sha256"] != manifest["assembled_sha256"]
    # A second producer ready notification cannot erase or replace provenance.
    observer._message({"type": "send", "payload": {
        "ready": True, "arch": "x64" if platform == "native_pc" else "arm64", "probe_source": {"submitted_sha256": "producer-forgery"}}}, None)
    assert observer.probe_modes["probe_source"] == manifest
    if not load_failure:
        observer.stop()


# Frozen pre-extraction source: PC27073143 / Android7d245a29 at43bb3bb.
# Phase 1 deeply compared all five complete stdout objects before business
# repairs (runtime/event-probe-reuse-phase1/final-receipt.json). The fault
# declarations were then deliberately corrected; their business truth is tested
# by test_event_probe_source_settlement/local_settlement, rather than freezing
# the old global failures. Every normal scenario still compares its whole JSON
# object, including all events, numeric fields and quality declarations. The
# additive producer-boundary contract has a second full-object hash below;
# the original pre-boundary projection must still match these frozen hashes.
@pytest.mark.parametrize("args,expected", [
    (["tests/native_pc_frida_probe_fixture.js", "event_probe_native_pc.js"],
     "342a5a5367e9c1de59e7387cc5db456cd699a75d24020ee04cbe92d4ab32e6c7"),
    (["tests/event_probe_quality_fixture.js"],
     "8a9be77df713875c4995d6fa31b0660337d605006d2447a35629a4123d24a068"),
    (["tests/native_pc_settlement_order_fixture.js"],
     "4973f5562e5615228d0b236fa8288cedf71a022a364cfafa7a2856d2cc457d1d"),
    (["tests/event_probe_pipeline_fixture.js"],
     "c164421621daaca45d03a4342542e27612b30ce782cce80e2a787f9bf97963be"),
    (["tests/event_probe_retained_queue_fixture.js", "event_probe_android2791.js"],
     "f0b9644db28cde752b8a2060487163a3ab9e9d7fb3bdde3071cdf9ce8264d2d5"),
])
def test_shared_runtime_preserves_complete_frozen_normal_wire_objects(args, expected):
    result = subprocess.run(["node", *args], cwd=ROOT, text=True, capture_output=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    payload = json.loads(result.stdout)
    if args == ["tests/native_pc_settlement_order_fixture.js"]:
        payload = {backend: {name: value for name, value in cases.items() if name not in ('rejected', 'without_legacy_wire')}
                   for backend, cases in payload.items()}
    elif args == ["tests/event_probe_pipeline_fixture.js"]:
        normal = ('target_return_before_apply_commit', 'nonlethal_cap', 'lethal_hit',
                  'full_block_unit_before_shield', 'full_block_unit_after_shield',
                  'late_amplification_130_after_unit', 'late_amplification_unrelated_after_unit',
                  'late_attenuation_after_unit', 'late_amplification_before_unit',
                  'late_amplification_during_unit', 'late_amplification_old_output')
        payload = {backend: {name: cases[name] for name in normal} for backend, cases in payload.items()}
    extended_hashes = {
        'tests/event_probe_quality_fixture.js': '5042a3c89ee5e2dd709f186c351463e355880461ca463f8bb3f7d6c825685987',
        'tests/native_pc_settlement_order_fixture.js': 'bc3792874c309d3aa292ae2b4d66cc6e17faf3348308424dcce31eabb7f7c6e2',
        'tests/event_probe_pipeline_fixture.js': '84776a0810f29b1dc79b2713f4a11cb84c045d316bf62f2eb6fbf9cb782d0592',
        'tests/event_probe_retained_queue_fixture.js': '3abb08e9fa139e8b24f2b3e5a71665d6075bfc066dbc6dcc8126f2b5727e5bed',
    }
    def digest(value):
        canonical = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
        return hashlib.sha256(canonical).hexdigest()

    terminal_read_hashes = {
        'tests/event_probe_quality_fixture.js': 'aa6e7945b7173194caf0ee09dce54d082eab9c502f40d152c6816f9a27db0b4b',
        'tests/native_pc_settlement_order_fixture.js': '411c11b96b97f139b147d01058f37fda7b78d3d794532e0f2e0fcdaec4febb83',
        'tests/event_probe_pipeline_fixture.js': '5d5a88a72f80795992fac843be86506ab1bacfc3a3d7379e2e4b190633d65a12',
    }

    def before_terminal_read(value):
        if isinstance(value, dict):
            if 'terminal_read_version' in value:
                assert type(value['terminal_read_version']) is int and value['terminal_read_version'] == 1
            return {key: before_terminal_read(item) for key, item in value.items()
                    if key != 'terminal_read_version'}
        if isinstance(value, list):
            return [before_terminal_read(item) for item in value]
        return value

    def before_source_local_quality(value):
        if isinstance(value, dict):
            additions = set()
            failure_fields = {'damage_settlement_failure_samples_version', 'damage_settlement_failure_samples'}
            if failure_fields & value.keys():
                from event_probe import settlement_failure_samples
                assert settlement_failure_samples(value) == []
                additions |= failure_fields
            source_fields = {'damage_settlement_source_quality_version',
                             'damage_settlement_unlocalized_unknown', 'damage_settlement_source_issues'}
            if source_fields & value.keys():
                assert value.get('quality_contract_version') == 1
                assert source_fields <= value.keys()
                assert type(value['damage_settlement_source_quality_version']) is int
                assert value['damage_settlement_source_quality_version'] == 1
                assert type(value['damage_settlement_unlocalized_unknown']) is bool
                assert isinstance(value['damage_settlement_source_issues'], list)
                assert len(value['damage_settlement_source_issues']) <= 128
                # These normal wire goldens cannot silently acquire a new
                # failure, localized or global. Failure cases have separate
                # real callback and hostile certificate tests.
                assert value['damage_settlement_source_issues'] == []
                assert value['damage_settlement_unlocalized_unknown'] is False
                additions |= source_fields
            if 'autochess_round_start_ready' in value:
                assert value.get('quality_contract_version') == 1 or value.get('ready') is True
                assert type(value['autochess_round_start_ready']) is bool
                additions.add('autochess_round_start_ready')
            if 'character_lifecycle_ready' in value:
                assert value.get('quality_contract_version') == 1 or value.get('ready') is True
                # These frozen scenarios do not install the optional typed
                # lifecycle methods. New producer fixtures prove the enabled path.
                assert value['character_lifecycle_ready'] is False
                additions.add('character_lifecycle_ready')
            if 'character_lifecycle_error' in value:
                assert value.get('ready') is True and value.get('character_lifecycle_ready') is False
                assert value['character_lifecycle_error'] is None or isinstance(value['character_lifecycle_error'], str)
                additions.add('character_lifecycle_error')
            if value.get('kind') == 'damage_settlement' and 'hp_before' in value:
                hp_fields = {'hp_before', 'hp_after', 'real_delta', 'cancel_reason'}
                assert hp_fields <= set(value)
                assert all(type(value[key]) in (int, float) for key in hp_fields)
                assert value['hp_before'] >= value['hp_after'] >= 0
                assert value['real_delta'] == -value['amount']
                assert abs(value['hp_before'] - value['hp_after'] + value['real_delta']) <= max(.01, value['amount'] * 1e-6)
                assert value['cancel_reason'] == 0
                additions |= hp_fields
            if 'source_instance_uid' in value:
                assert value.get('kind') in ('damage', 'healing', 'damage_settlement', 'skill_start', 'skill_end')
                assert type(value['source_instance_uid']) is int and 0 < value['source_instance_uid'] <= 0xffffffff
                assert isinstance(value.get('source'), str) and value['source'].startswith(('char_', 'token_'))
                additions.add('source_instance_uid')
            if 'skill_cast_invocation' in value:
                assert value.get('kind') == 'skill_end'
                assert (value.get('proof') or {}).get('method') in ('BasicSkill.OnCastFinish',
                    'Character.OnAfterSkill', 'Character.OnSkillFinish', 'Character.SwitchOutFromSkillState')
                assert type(value['skill_cast_invocation']) is int and 0 < value['skill_cast_invocation'] <= 9007199254740991
                assert 'source_instance_uid' in value
                additions.add('skill_cast_invocation')
            # No lifecycle capability exists in these old normal scenarios;
            # never erase a newly invented birth/terminal event to match a hash.
            assert 'actor_lifecycle' not in value and 'lifecycle_baseline' not in value
            if 'native_battle_state' in value:
                assert isinstance(value.get('native_identity'), dict)
                assert type(value['native_battle_state']) is int and value['native_battle_state'] in (2, 3)
                additions.add('native_battle_state')
            return {key: before_source_local_quality(item) for key, item in value.items() if key not in additions}
        if isinstance(value, list):
            return [before_source_local_quality(item) for item in value]
        return value

    # Validate only the additive, typed contract above, then compare every
    # original event/number/quality field against its unchanged frozen hash.
    prior_payload = before_source_local_quality(payload)
    modern_hashes = {
        # Deliberate v7 single-certificate wire. The pre-migration hashes above
        # remain historical evidence, not a demand to recreate deleted events.
        'tests/native_pc_settlement_order_fixture.js': '0d954c7302d8f446eb521993b2a8161f6522013f9c4ebc322d39be8e74b13733',
        'tests/event_probe_pipeline_fixture.js': '3d5ad51722d9f3532c41162693ab1e2ed57a8b94281391f0631149905105a153',
    }
    if args[0] in modern_hashes:
        assert digest(payload) == modern_hashes[args[0]]
        for cases in payload.values():
            for report in cases.values():
                assert not any(event['kind'] in ('damage', 'hp_damage', 'elemental_burst')
                               for event in report['batch']['events'])
    else:
        assert digest(prior_payload) == terminal_read_hashes.get(args[0], extended_hashes.get(args[0], expected))
        assert digest(before_terminal_read(prior_payload)) == extended_hashes.get(args[0], expected)
    additions = {'initial_boundary', 'initial_boundary_diagnostics', 'terminal_boundary_diagnostics'}
    observed_additions = set()

    def assert_boundary_contract(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if key in additions:
                    observed_additions.add(key)
                if key == 'initial_boundary' and item is not None:
                    assert set(item) == {'version', 'source', 'method', 'phase', 'state', 'hooks_ready',
                        'native_identity', 'native_stage_id', 'native_generation', 'native_process_pid',
                        'native_frame', 'native_fixed_time', 'frame', 'game_time', 'sequence', 'epoch',
                        'active', 'damage_settlement_scope'}
                    assert item['version'] == 1 and item['source'] == 'native-pc-producer'
                    assert item['method'] == 'BattleController.set_state' and item['phase'] == 'leave'
                    assert item['state'] == 2 and item['hooks_ready'] is True
                    assert item['frame'] == item['native_frame'] == item['sequence'] == item['active'] == 0
                    assert item['game_time'] == 0 and item['native_fixed_time'] == '0'
                    assert set(item['native_identity']) == {'controller', 'native', 'logger', 'stats', 'level'}
                if key in ('initial_boundary_diagnostics', 'terminal_boundary_diagnostics'):
                    counters = ({'attempts', 'captured', 'rejected', 'invalidated'} if key.startswith('initial_')
                        else {'destroy_entered', 'destroy_left', 'candidates', 'captured', 'rejected', 'invalidated'})
                    assert set(item) == counters | {'last_rejection'}
                    assert all(type(item[name]) is int and 0 <= item[name] <= 1000000 for name in counters)
                    assert item['last_rejection'] is None or (
                        isinstance(item['last_rejection'], str) and 0 < len(item['last_rejection']) <= 64
                        and all(character in 'abcdefghijklmnopqrstuvwxyz_' for character in item['last_rejection']))
                assert_boundary_contract(item)
        elif isinstance(value, list):
            for item in value:
                assert_boundary_contract(item)

    assert_boundary_contract(payload)
    if args[0] in extended_hashes:
        assert 'terminal_boundary_diagnostics' in observed_additions

    def original_contract(value):
        if isinstance(value, dict):
            return {key: original_contract(item) for key, item in value.items() if key not in additions}
        if isinstance(value, list):
            return [original_contract(item) for item in value]
        return value

    if args[0] not in modern_hashes:
        assert digest(original_contract(before_terminal_read(prior_payload))) == expected
