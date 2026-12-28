"""Audit pinned SK-5 observations, independently of SDK and restart policy.

This only reads known artifacts under the run root. A successful result describes
battle data recorded through sandbox exit, never a natural end or runtime approval.
No controller, application, service or network is contacted.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
from dataclasses import dataclass
from decimal import Decimal
import math
import re
import sys
from pathlib import Path, PureWindowsPath
from uuid import UUID

from acceptance.prepare_ark41 import RC58_CANDIDATE, archived_probe, sk5_candidate
from acceptance.compare_pc_live_probes import (
    _same, _verify_terminal, _verify_terminal_archive, _verify_terminal_response, _verify_terminal_tail,
)
from battle_lifecycle import BattleRuntime
from capture_battles import replay_journal
from damage_settlement import DamageSettlement
from deployment_lifecycle import lifecycle_proof
from event_probe import (NATIVE_PC_CONTRACT, _native_pc_mark_binding_valid, native_pc_event_source,
                         verified_native_battle_start)
from event_stream import baseline_barrier
from native_pc.native_hook_source import NativeHookEventProbe
from native_pc.probe_native_pc import PC_2801_BUILD_ID, PC_2801_FILES

HEAD = RC58_CANDIDATE["head"]
SCENARIO = "785559d549fb0a8afc3fdff427fd0bbc47c8dd97ae4bd4b627095655ed7bf3e7"
SCENARIO_SEED = 20261203
FRAMEWORK_LOG = "coexistence/framework/logs/ArkFramework.log"
LEAVE_RESULT = "已离开本地战斗，返回 home"
CANDIDATE = RC58_CANDIDATE["sha256"]
FRAMEWORK = "34c498f95481f03084ee27bdf170284d571e7f05b564ae51b03f07ba6d490838"
ACTOR = "char_1045_svash2"
EAGLE = "token_10057_svash2_eagle3"
LEVEL = "Obt/Weekly/level_weekly_armor_5"
OPERATION_FRAMES = (487, 2243)
DEPLOY_FRAME, WITHDRAW_FRAME = OPERATION_FRAMES
HISTORY = "coexistence/capture/state/history"
EPOCH = 116444736000000000
DAMAGE = 153
PRODUCTION_DLL = "collector/native_pc/native_event_runtime/ArkDPS.NativeEvents.dll"


class Refused(ValueError):
    """Only fixed error codes leave the audit. Do not expose raw case data."""


def require(test, reason):
    if not test:
        raise Refused(reason)


def number(x):
    return type(x) in (int, float) and math.isfinite(x)


def numeq(value, expected):
    return number(value) and value == expected


def unique(pairs):
    data = dict(pairs)
    require(len(data) == len(pairs), "duplicate_json_key")
    return data


def preserve_clock_fields(raw, decoded):
    """Keep JSON clock tokens exact without changing other numeric field types."""
    exact = json.loads(raw, parse_float=Decimal)
    for path in (("started_at",), ("ended_at",), ("game_startup", "confirmed_at"),
                 ("arkpie_ready", "started_at"), ("data", "started_at"), ("wall",),
                 ("data", "sample", "observed_at"), ("data", "observed_at"),
                 ("last_sample", "observed_at")):
        target, source = decoded, exact
        for key in path[:-1]:
            target = target.get(key) if isinstance(target, dict) else None
            source = source.get(key) if isinstance(source, dict) else None
        if isinstance(target, dict) and path[-1] in target:
            target[path[-1]] = source[path[-1]]
    # The controller copies the first hit's publication clocks from the journal.
    if isinstance(decoded, dict) and isinstance(decoded.get("rounds"), list):
        for hit, original in zip(decoded["rounds"], exact["rounds"]):
            if isinstance(hit, dict) and isinstance(hit.get("publication"), dict):
                for key in ("wall", "observed_at"):
                    if key in hit["publication"]:
                        hit["publication"][key] = original["publication"][key]
    return decoded


def clock_number(value):
    return type(value) in (int, float, Decimal) and Decimal(str(value)).is_finite()


def ns_to_seconds(value):
    return Decimal(value) / 1_000_000_000


def decode(raw, *, exact_clocks=False):
    def reject(_):
        raise Refused("invalid_number")
    decoded = json.loads(raw, object_pairs_hook=unique, parse_constant=reject)
    return preserve_clock_fields(raw, decoded) if exact_clocks else decoded


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


class Evidence:
    """Bind fingerprints, file stamps and paths to one immutable on-disk run."""
    def __init__(self, run_dir):
        self.dir = run_dir
        self.digests = {}
        self.stamps = {}

    def read(self, name):
        p = self.dir / name
        require(p.resolve(strict=True) == p and p.is_file(), "unexpected_path")
        before = p.stat()
        raw = p.read_bytes()
        after = p.stat()
        require(before.st_ino == after.st_ino and before.st_mtime_ns == after.st_mtime_ns
                and before.st_size == len(raw) == after.st_size, "case_changed_while_reading")
        self.digests[name] = digest(raw)
        self.stamps[name] = after.st_mtime_ns
        return raw

    def obj(self, name, *, exact_clocks=False):
        return decode(self.read(name), exact_clocks=exact_clocks)

    def verify_unchanged(self):
        for name, expected in self.digests.items():
            p = self.dir / name
            require(p.resolve(strict=True) == p and digest(p.read_bytes()) == expected
                    and p.stat().st_mtime_ns == self.stamps[name], "evidence_changed")


def loaded_result(seed):
    return f"录像回放已装载：scenario.json，{len(OPERATION_FRAMES)} 个操作，seed={seed}，普通关卡"


def check_replay_plan(scene, recorded, timeline):
    """The pinned SK-5 replay has one branch and one command at each of two frames."""
    meta = scene["meta"]
    start = meta["start"]
    require([member["id"] for member in start["squad"]] == [ACTOR], "replay_squad")
    require(timeline["stage_code"] == "SK-5" and timeline["source"] == "replay"
            and timeline["source_file"] == "scenario.json", "replay_timeline")
    operations = scene["tree"]["nodes"][0]["operations"]
    require(set(operations) == {str(frame) for frame in OPERATION_FRAMES}
            and all(len(commands) == 1 for commands in operations.values())
            and _same(timeline.get("operation_count"), len(operations)), "deployment_plan")
    for document, tree in ((recorded, recorded["tree"]), (timeline, timeline)):
        actual = document.get("meta") or {}
        setup = actual.get("start") or {}
        require(_same(setup.get("squad"), start["squad"]), "replay_squad")
        nodes = tree.get("nodes")
        require(all(actual.get(k) == meta[k] for k in ("stage_id", "stage_code"))
                and all(setup.get(k) == start[k] for k in ("kind", "text", "path"))
                and isinstance(nodes, list) and len(nodes) == 1
                and _same(nodes[0].get("operations"), operations), "deployment_plan")


def check_framework_seeds(raw, pid, seed):
    """Match one application between each load and leave in the owned process."""
    require(type(seed) is int, "replay_seed")
    applied = re.compile(rf"timeline seed observed=-?[0-9]+ requested={seed} applied={seed} locked=0")
    actions = []
    for line in raw.decode("utf-8-sig").splitlines():
        match = re.fullmatch(r"\[[^\]]+\]\[PID ([0-9]+)\]\[[0-9]+\] BetterBattle: (.*)", line)
        if not match:
            continue
        owner, message = match.groups()
        if not message.startswith(("录像回放已装载", "timeline seed", LEAVE_RESULT)):
            continue
        require(owner == str(pid), "replay_seed")
        if message.startswith("录像回放已装载"):
            require(message == loaded_result(seed), "replay_seed")
            actions.append("load")
        elif message.startswith("timeline seed"):
            # A post-leave timeline can report the old observed seed with no request.
            if message == f"timeline seed observed={seed} requested=-1 applied=-1 locked=1":
                require(actions and actions[-1] == "leave", "replay_seed")
                continue
            require(applied.fullmatch(message), "replay_seed")
            actions.append("apply")
        elif message == LEAVE_RESULT:
            actions.append("leave")
    require(actions == ["load", "apply", "leave"] * 2, "replay_seed")


def check_snapshot(hit, leave, seed=SCENARIO_SEED):
    active, start, end = hit["hit_status"], hit["start_status"], leave["status"]
    require(hit["battle_id"] == hit["session"] == leave["session"] == leave["battle_id"]
            and hit["frame"] == leave["hit_frame"], "battle_pair")
    for s, done, lower, upper in ((start, "0", 0, DEPLOY_FRAME), (active, "1", DEPLOY_FRAME, WITHDRAW_FRAME)):
        require(s["ok"] is True and s["phase"] == "replay" and type(s["battle"]) is int and s["battle"] == 1
                and s["stage_input"] == "wk_armor_5" and s["stage"] == LEVEL
                and s["replay"]["active"] == "1" and s["replay"]["file"] == "scenario.json", "active_replay")
        require(s.get("result") == loaded_result(seed), "replay_seed")
        replay = s["replay"]
        frame = replay.get("frame")
        # The replay cursor may trail the status frame. Both must be in the same operation interval.
        require(replay.get("total") == str(len(OPERATION_FRAMES))
                and replay.get("operations") == replay.get("next") == done
                and type(s.get("frame")) is int and isinstance(frame, str) and re.fullmatch(r"[0-9]+", frame)
                and lower <= int(frame) <= s["frame"] < upper, "replay_progress")
    require(active["damage"]["ended"] == "0" and type(end.get("frame")) is int
            and DEPLOY_FRAME <= hit["frame"] <= active["frame"] <= end["frame"] < WITHDRAW_FRAME,
            "replay_progress")
    require(type(end.get("battle")) is int and end["battle"] in (0, 1)
            and end["ok"] is True and end["result"] == LEAVE_RESULT
            and end["phase"] == "ended" and end["playing"] == "0"
            and end["replay"]["active"] == "0" and end["damage"]["ended"] == "1", "exit_snapshot")
    if end["battle"] == 1:
        # Match sandbox_leave_after when BetterBattle retains the previous battle on return home.
        require(end.get("stage") == active["stage"] and end.get("state") == "3" and end.get("paused") == "0"
                and end.get("stage_cleared") is True and end.get("stage_input") == ""
                and end["replay"].get("file") == "" and end["damage"].get("battle"), "exit_snapshot")
    for s in (active, end):
        dm = s["damage"]
        require(dm["started"] == "1" and dm["partial"] == dm["overrun"] == "0"
                and int(dm["events"]) >= 1 and float(dm["actual"]) == int(dm["events"]) * DAMAGE
                and dm["battle"] == active["damage"]["battle"], "betterbattle_counters")
    require(hit["started_ns"] < start["mtime_ns"] <= active["mtime_ns"] <= leave["issued_ns"]
            < end["mtime_ns"] and leave["issued_ns"] < end["home_sync_s"] * 10**9, "sample_chronology")


def check_settlement(item, prior_hp):
    """The pinned physical hit has one v2 target callback and one modifier."""
    reason = "damage_not_reconciled"
    require(number(prior_hp) and numeq(item.get("hp_before"), prior_hp)
            and numeq(item.get("hp_after"), prior_hp - DAMAGE) and item["hp_after"] > 0
            and numeq(item.get("real_delta"), -DAMAGE) and numeq(item.get("amount"), DAMAGE)
            and numeq(item.get("nominal_amount"), DAMAGE) and numeq(item.get("shield_absorbed"), 0)
            and _same(item.get("damage_type"), 1) and _same(item.get("target_type"), 0)
            and _same(item.get("cancel_reason"), 0) and item.get("killed") is False, reason)
    callback = {key: item[key] for key in (
        "source", "source_character_uid", "target_uid", "frame", "game_time", "hp_before")}
    require(_same(item.get("proof"), {
        "settlement_wire_version": 2, "method": "Entity.ApplyModifier",
        "evidence_method": "Unit.OnTakeDamage+Entity.ApplyModifier",
        "type": item["damage_type"], "target": item["target_type"],
        "native_modifier_observation": {"version": 1, "method": "Entity.ApplyModifier",
                                        "amount": item["nominal_amount"]},
        "target_callback_checkpoint": {"version": 1, "method": "Unit.OnTakeDamage",
                                       "returned": True, **callback},
    }), reason)


def check_events(events, hit, leave, timeline, actor_uid):
    # The queued leave can race with another normal 153-point hit. Bind both
    # snapshots to the transactions visible at that time, not to one fixed sum.
    require([e["kind"] for e in events[:4]] == ["enemy_enter"] * 3 + ["character_born"],
            "missing_deployment")
    require(all(a["sequence"] + 1 == b["sequence"] and a["frame"] <= b["frame"]
                for a, b in zip(events, events[1:])), "event_order")
    born = events[3]
    instance = born.get("source_instance_uid")
    require(born["frame"] == 488 and born.get("source") == ACTOR
            and _same(born.get("source_character_uid"), actor_uid)
            and lifecycle_proof(born.get("actor_lifecycle"), kind=born["kind"], actor=actor_uid,
                                instance=instance, frame=born["frame"], game_time=born["game_time"]) == "born",
            "deployment_identity")
    losses = []
    health = {}
    for item in events:
        if item is born:
            continue
        if item["kind"] == "enemy_enter":
            # Enemy entry carries its battle UID in target_instance. Settlement
            # uses target_uid for that ID and target_instance for an address.
            target = (item["target"], item["target_instance"])
            require(target not in health and item["hp_after"] == 3700, "enemy_baseline")
            health[target] = item["hp_after"]
            continue
        require(item["kind"] == "damage_settlement" and item["settlement_complete"] is True
                and item.get("source") == ACTOR and _same(item.get("source_character_uid"), actor_uid)
                and _same(item.get("source_instance_uid"), instance), "damage_identity")
        target = (item["target"], item["target_uid"])
        check_settlement(item, health.get(target))
        health[target] = item["hp_after"]
        losses.append(item)
    require(losses and losses[0]["frame"] == 769, "missing_hit")
    for s in (hit["hit_status"], leave["status"]):
        count = int(s["damage"]["events"])
        require(count == sum(item["frame"] <= s["frame"] for item in losses), "inconsistent_hit_count")
    if timeline is not None:
        markers = timeline["damage_hits"]
        require(int(hit["hit_status"]["damage"]["events"]) <= len(markers) <= len(losses), "timeline_hit_count")
        for marker, item in zip(markers, losses):
            require(marker["frame"] == item["frame"] and marker["actor"] == ACTOR
                    and marker["value"] == DAMAGE and _same(marker["actor_uid"], instance)
                    and str(marker["target_uid"]) == item["target_uid"] and marker["target"] == item["target"],
                    "first_timeline")
    return losses


def physical_damage(values, amount):
    return (isinstance(values, dict) and numeq(values.get("physical"), amount)
            and all(numeq(values[k], 0) for k in ("arts", "true", "elemental") if k in values))


def expected_settlement(stats, losses):
    """Use the production v7 ledger at this publication or archive clock."""
    meter = DamageSettlement()
    for hit in losses:
        before = hit.get("mitigation_before")
        require(number(before) and before > 0 and numeq(hit.get("mitigation_after"), DAMAGE),
                "damage_not_reconciled")
        # check_events binds the fixed scene's nonlethal physical hits to the
        # HP chain and rejects any skill, shield or other event outside the plan.
        meter.hit(hit["game_time"], hp=DAMAGE, shield=0, kind="physical", complete=True,
                  skill=False, nominal=DAMAGE, before=before, after=DAMAGE, overkill=0)
    now = stats["game_time"]
    return meter.result(stats["coverage_start"], now, now, stream_complete=True,
                        live=not stats["ended"], include_overkill=True)


def check_damage(stats, losses, reason):
    row = stats["rows"][ACTOR]
    settled = expected_settlement(stats, losses)
    require(settled["mitigation_complete"] is bool(losses), reason)
    start = stats["coverage_start"]
    end = stats["game_time"] if stats["ended"] else None
    overkill = dict(overkill_damage=settled["overkill_damage"],
                    overkill_coverage_complete=settled["overkill_coverage_complete"],
                    overkill_coverage_start=start, overkill_coverage_end=end)
    require(_same({k: stats[k] for k in overkill if k in stats}, overkill), reason)

    # Statistics._partial_row has no provider observation without a separate
    # shield event. The zero absorption on the target only proves the hit.
    projected = dict(
        settled_damage=settled,
        partial_damage=dict(settled, observed_shield_absorbed=None, shield_observation_window=None),
        shield_absorbed=0, shield_unknown=False, shield_coverage_start=start,
        event_coverage_complete=True, event_coverage_end=end,
        mitigation_unknown_reason=settled["mitigation_reason"],
        overkill_type_complete=settled["overkill_coverage_complete"], recent_overkill_damage=None,
        **overkill,
    )
    for key in ("mitigation_matched_hits", "overkill_damage_by_type", "overkill_unknown_reason",
                "engagement_damage", "active_damage", "skill_split_complete", "skill_split_effective_complete"):
        projected[key] = settled[key]
    # The first paired hit establishes the mitigation values. Until then the
    # observed and complete values must both be explicitly unknown.
    for key in ("mitigation_before", "mitigation_after", "mitigation_rate", "skill_damage",
                "non_skill_damage", "skill_damage_effective", "non_skill_damage_effective"):
        projected[key] = projected["observed_" + key] = settled["observed_" + key]
    require(_same({k: row[k] for k in projected if k in row}, projected), reason)

    amount = DAMAGE * len(losses)
    require(numeq(row.get("effective_damage"), amount), reason)
    totals = (row.get("damage"), row.get("observed_damage"))
    if losses:
        require(all(numeq(value, amount) for value in totals)
                and physical_damage(row.get("damage_by_type"), amount), reason)
    else:
        # Before the first counter snapshot the native and observed totals may be unknown.
        require(all(value is None or numeq(value, 0) for value in totals), reason)


def check_published_damage(publication, sample, losses):
    count = len(losses)
    stats = publication["statistics"]
    rows = stats["rows"]
    reason = "published_damage" if count else "premature_damage"
    # A late start also makes lifecycle presence incomplete. Preserve the coverage failure.
    require(numeq(stats.get("coverage_start"), 0), "archive_coverage")
    require(set(rows) == {ACTOR} or (not count and rows == {}), reason)
    amount = count * DAMAGE
    # An empty pre-hit read can explicitly lack a native total. Only the
    # projected sum becomes zero. Neither a missing key nor a hit qualifies.
    require("global_total" in sample and "global_total" in publication
            and _same(sample["global_total"], publication["global_total"]), reason)
    if count or sample.get("rows") != [] or sample["global_total"] is not None:
        require(numeq(publication["global_total"], amount), reason)
    require(numeq(publication.get("sum_damage"), amount), reason)
    if count or sample.get("sum_damage") is not None:
        require(_same(sample.get("sum_damage"), publication["sum_damage"]), reason)
    if rows:
        check_damage(stats, losses, reason)
    # Reuse the window's projection, including rates and the distinction between zero and unknown.
    display, total, complete = BattleRuntime.display_damage_rows(stats)
    require(_same(publication.get("rows"), display) and total == publication["sum_damage"]
            and publication.get("statistics_complete") is complete, reason)
    native = publication.get("native_rows")
    require(isinstance(native, list) and _same(sample.get("rows"), native),
            "invalid_terminal_boundary" if sample.get("state") == 3 else reason)
    if count or native:
        require(len(native) == 1 and isinstance(native[0], dict) and native[0].get("id") == ACTOR
                and numeq(native[0].get("damage"), amount), reason)
    if count:
        require(physical_damage(native[0], amount)
                and publication["statistics_complete"] is True and stats["totals_complete"] is True
                and publication["frame"] >= 769 and all(rows[ACTOR].get(k) is True for k in (
                    "counter_snapshot_complete", "event_coverage_complete",
                    "lifecycle_presence_complete", "presence_complete")), reason)


def check_archive(arc, hist, final, ordinal, root, hit, leave, losses, sequence):
    bid = hit["battle_id"]
    st = arc["statistics"]
    require(all(_same(hist[k], v) for k, v in arc.items()), "archive_readback_mismatch")
    require(arc["battle_id"] == st["session"] == st["adapter_session"] == bid
            and arc["generation"] == ordinal and arc["event_status"] == "finished"
            and arc["event_error"] is None and arc["reason"] == "battle_absent", "archive_identity")
    require(st["ended"] is True and st["totals_complete"] is True and numeq(st["coverage_start"], 0)
            and set(st["rows"]) == {ACTOR} and st["snapshot_revision"] == final["snapshot_revision"],
            "archive_coverage")
    require(numeq(st.get("game_time"), final["game_time"]), "archive_clock")
    require(all(st[k] == [] for k in ("unknown_sources", "unmapped_tokens", "missing_fields",
                                     "mapping_conflicts", "ambiguous_sources")), "archive_unattributed")
    row = st["rows"][ACTOR]
    require(row["counter_snapshot_complete"] is True and row["event_coverage_complete"] is True
            and row["lifecycle_presence_complete"] is True and row["lifecycle_terminal_complete"] is True
            and row["presence_complete"] is True, "archive_lifecycle")
    check_damage(st, losses, "archive_damage")
    meta = arc["metadata"]
    require(meta["event_source_prefix_complete"] is True and meta["stage_id"] == LEVEL
            and meta["final_counter_status"] == "verified_at_final_watermark"
            and meta["terminal_ack_status"] == "confirmed" and meta["terminal_pending"] is False,
            "missing_terminal_ack")
    for key in ("event_source_final_watermark", "native_counter_watermark"):
        marker = meta[key]
        require(marker["sequence"] == sequence == final["event_watermark"]["sequence"]
                and marker["frame"] == final["frame"] == arc["last_sample"]["frame"] == leave["status"]["frame"]
                and marker["native_process_pid"] == root["pid"]
                and marker["native_session"] == hit["native_session"] == arc["last_sample"]["native_session"]
                and marker["native_generation"] == ordinal, "archive_watermark")


def bound_prefix(entry, current, cursor, previous, seq):
    """Recover only the certified range before a later physical baseline."""
    evidence = entry["events"]
    dr = evidence["drain"]
    if not any(k.startswith("native_battle_start_") for k in dr):
        return [], None
    require(entry["kind"] == "sample" and dr["events"] == [], "invalid_prefix_position")
    sample = entry["sample"]
    try:
        result = verified_native_battle_start(sample, dr, evidence["after"])
    except (ValueError, KeyError, TypeError, AttributeError, ArithmeticError) as err:
        raise Refused("invalid_first_read") from err
    require(result is not None, "missing_start_proof")
    origin, events = result
    require(sample.get("native_session") == dr["native_session"] == current
            and type(dr["after"]) is int and type(dr["through"]) is int
            and dr["after"] == dr["through"] == seq == cursor + len(events)
            and origin["sequence"] == cursor, "wrong_start_cursor")
    receipt = dict(version=origin["version"], read_after=cursor, read_through=seq,
                   first_sample_frame=sample["frame"], count=len(events))
    if origin["version"] == 1:
        require(previous is None and cursor == 0, "unexpected_sequence_reset")
        return events, receipt
    require(previous is not None, "no_previous_archive")
    terminal, metadata, prior_session = previous
    require(isinstance(terminal, dict) and metadata.get("terminal_ack_status") == "confirmed"
            and metadata.get("terminal_pending") is False, "prior_terminal_unconfirmed")
    # A v8 transition is valid for the ledger but lacks SK-5's prior destroy receipt.
    require("previous_terminal" in origin, "missing_previous_terminal")
    witness = origin["previous_terminal"]
    require(witness["acknowledged"] == cursor and prior_session != current
            and prior_session.split(":")[:2] == current.split(":")[:2], "previous_process_changed")
    expected = {k: v for k, v in witness.items() if k != "acknowledged"}
    expected.update(native_session=prior_session, source_build=dr["source_build"])
    expected.update({k: terminal[k] for k in (
        "frame", "game_time", "native_frame", "native_fixed_time", "native_identity")})
    for anchor in (terminal, metadata["event_source_final_watermark"], metadata["native_counter_watermark"]):
        require(all(type(anchor.get(k)) is type(v) and anchor[k] == v for k, v in expected.items()),
                "wrong_previous_terminal")
    return events, receipt


def advance_event_clock(previous, point):
    """Keep events and confirmed sampling watermarks on one battle clock."""
    frame, when = point.get('frame'), point.get('game_time')
    require(type(frame) is int and frame >= 0 and number(when) and when >= 0, 'invalid_event_clock')
    if previous is not None:
        last_frame, last_time = previous
        require(frame >= last_frame, 'event_order')
        require(when >= last_time and (frame != last_frame or when == last_time), 'event_clock_order')
    return frame, when


def production_source(directory, pin):
    """Both frozen SK-5 packages use the CN build layout without any optional source prefixes."""
    try:
        assembled = archived_probe(directory / "coexistence/candidate/ArkDPS", pin)
        submitted = native_pc_event_source(assembled.source, PC_2801_BUILD_ID)
    except (OSError, ValueError, KeyError, RuntimeError) as error:
        raise Refused("wrong_production_payload") from error
    return dict(assembled.audit(), provider="arkdps-native-hooks", protocol=1, frida_required=False,
                experimental=False, live_acceptance="not_verified_for_this_run",
                submitted_sha256=digest(submitted.encode("utf-8")),
                dll_sha256=pin["members_sha256"][PRODUCTION_DLL])


def check_connection(connected, ready, summary, root):
    """Match the single reported connection to the host and both post-connection receipts."""
    identity = [root["pid"], root["birth_filetime"]]
    require(all(type(part) is int for part in identity)
            and all(_same(row.get("pid"), identity[0]) and _same(row.get("process_instance"), identity)
                    for row in (connected, ready)), "wrong_ready_identity")
    reason = "invalid_connection_diagnostics"
    diag = connected.get("diagnostics")
    require(isinstance(diag, dict) and diag.get("connection_ok") is True
            and diag.get("status") == "ready_unique" and diag.get("version_status") == "compatible"
            and diag.get("platform") == "native_pc" and diag.get("error") == ""
            and "code" in diag and diag["code"] is None
            and _same([diag.get("process_pid"), diag.get("process_created_filetime")], identity), reason)
    # Compare Windows names lexically. Never resolve a path supplied by the journal on the host.
    game = PureWindowsPath(root["image"]).parent
    require(game.is_absolute() and all(
        isinstance(row.get("native_game_root"), str) and PureWindowsPath(row["native_game_root"]) == game
        for row in (diag, ready, summary)), reason)
    build = PC_2801_BUILD_ID
    require(diag.get("version_actual") == diag.get("version_expected") == build
            and ready.get("game_version") == summary.get("game_version") == build, reason)
    files = [dict(file=name, sha256=sha, sha256_matches=True) for name, sha in PC_2801_FILES.items()]
    expected_build = dict(known_build=True, amd64=True, source_build=build, files=files)
    require(_same(diag.get("details"), dict(fixed_module_bytes_match=True, build=expected_build)), reason)
    env = connected.get("environment")
    require(isinstance(env, dict) and env.get("platform") == "native_pc"
            and env.get("game_client_version") == env.get("game_client_expected") == build
            and env.get("version_status") == "compatible"
            and all(_same(row["log_header"].get("environment"), env) for row in (ready, summary)), reason)


def pinned_capture(record, pin):
    return (record.get("head") == pin["head"] and record.get("stage") == "SK-5"
            and record.get("platform") == "native_pc" and record.get("native_pc_event_backend") == "native"
            and record.get("require_events") is True and record.get("event_observation") is True)


def capture_configuration(record):
    """Fields copied unchanged by capture_cli, before and after connection."""
    fields = ("head", "stage", "platform", "native_pc_event_backend", "event_observation", "require_events",
              "native_game_root", "frida_remote", "adb", "serial", "capture_seconds_after_baseline",
              "baseline_poll_seconds", "steady_poll_seconds", "arkframework_root", "maa_job_sha256")
    config = {key: record[key] for key in fields if key in record}
    if "log_header" in record:
        config["log_header"] = {k: v for k, v in record["log_header"].items() if k != "environment"}
    return config


def ready_matches(receipt, recorded):
    # Plain dict equality accepts 1 for true. Keep exact decimal clock comparison
    # and compare the immutable configuration with JSON types intact.
    return (isinstance(receipt, dict) and receipt == recorded
            and _same(capture_configuration(receipt), capture_configuration(recorded)))


def check_capture_metadata(metadata, ready, summary, wall, pin):
    # capture_cli takes started_at before writing the first journal row.
    clocks = [record.get("started_at") for record in (metadata, ready, summary)]
    require(all(map(clock_number, clocks)) and len({Decimal(str(v)) for v in clocks}) == 1
            and clocks[0] <= wall, "capture_start_mismatch")
    config = capture_configuration(metadata)
    require(pinned_capture(metadata, pin) and _same(config, capture_configuration(summary))
            and _same(config, capture_configuration(ready)), "capture_boundary")


def mitigation_ready(point):
    diagnostics = point.get("mitigation_diagnostics")
    return (point.get("mitigation_ready") is True and point.get("mitigation_error") is None
            and isinstance(diagnostics, dict) and diagnostics.get("no_event_ready") is True
            and diagnostics.get("factory_ready") is True and diagnostics.get("no_event_error") is None
            and diagnostics.get("factory_error") is None)


def check_native_readiness(seen, ready, root, pin, expected_probe):
    """Both pinned startup orders record the same handoff before the first replay command."""
    require("connected" in seen, "connection_outside_boundary")
    require(list(seen) == ["metadata", "connected", "observer_ready", "native_pc_bootstrap"],
            "missing_native_readiness")
    observer = seen["observer_ready"]
    require(isinstance(observer, dict) and isinstance(expected_probe, dict)
            and expected_probe.get("dll_sha256") == pin["members_sha256"][PRODUCTION_DLL]
            and _same(observer.get("probe_source"), expected_probe), "wrong_production_payload")
    require(ready.get("head") == pin["head"] and ready.get("native_pc_event_backend") == "native"
            and ready.get("status") == "observer_ready" and ready.get("event_status") == "ready"
            and "event_error" in ready and ready["event_error"] is None, "wrong_ready_identity")
    ready_fields = ("enemy_entry_ready", "source_character_uid_ready", "skill_ready", "skill_cast_state_ready",
                    "enemy_phase_ready", "enemy_state_ready", "enemy_max_hp_ready",
                    "mitigation_no_event_ready", "mitigation_factory_ready")
    require(mitigation_ready(observer) and all(observer.get(k) is True for k in ready_fields)
            and all(value is None for key, value in observer.items() if key.endswith("_error")),
            "invalid_observer_ready")
    check_native_bootstrap(seen["native_pc_bootstrap"], [root["pid"], root["birth_filetime"]], expected_probe)


def check_native_bootstrap(boot, identity, expected_probe):
    """The observer must have claimed the preparation for this process and these package bytes."""
    require(isinstance(boot, dict), "invalid_native_bootstrap")
    lease = boot.get("lease")
    # The startup owner accepts only a process born after this watch was armed.
    armed = boot.get("armed_filetime")
    counters = ("watch_generation", "material_generation", "ready_generation", "active_observers")
    require(boot.get("status") == "ready" and "error" in boot and boot["error"] is None
            and "code" in boot and boot["code"] is None
            and boot.get("provider") == expected_probe["provider"] and boot.get("frida_required") is False
            and boot.get("cancelled") is False and boot.get("material_ready") is True
            and boot.get("expected_resident") is True and boot.get("thread_alive") is True
            and boot.get("pending_loader") is False and boot.get("recovery") == "automatic"
            and type(armed) is int and EPOCH < armed < identity[1]
            and all(type(boot.get(k)) is int and boot[k] > 0 for k in counters)
            and isinstance(lease, dict) and _same([lease.get("pid"), lease.get("created")], identity)
            and isinstance(lease.get("source_build"), str) and lease["source_build"],
            "invalid_native_bootstrap")
    require(lease["source_build"] == PC_2801_BUILD_ID, "wrong_source_build")
    prepared = boot.get("preparation")
    require(isinstance(prepared, dict) and prepared.get("prepared") is True
            and prepared.get("claimed") is True and prepared.get("closed") is False
            and prepared.get("cleanup_errors") == {}
            and _same(prepared.get("process_instance"), identity)
            and prepared.get("source_build") == lease["source_build"]
            and prepared.get("source_sha256") == expected_probe["submitted_sha256"]
            and prepared.get("dll_sha256") == expected_probe["dll_sha256"], "invalid_native_preparation")


def physical_sample(entry, hit, feed, wall, previous):
    """Bind the physical read before any drain or publication can use it."""
    sample = entry.get("sample")
    reason = "invalid_first_read" if previous is None else "invalid_sample_read"
    require(isinstance(sample, dict), reason)
    metadata = sample.get("battle_metadata")
    require(isinstance(metadata, dict) and metadata.get("platform") == "native_pc"
            and metadata.get("stage_id") == LEVEL and isinstance(sample.get("battle_identity"), list), reason)
    require(type(sample.get("state")) is int and sample["state"] == (3 if entry["kind"] == "terminal" else 2),
            "publication_lifecycle")
    lifecycle, roster = entry.get("lifecycle"), entry.get("roster")
    require(isinstance(lifecycle, dict) and isinstance(roster, dict)
            and _same(lifecycle.get("battle"), sample["battle_identity"])
            and _same(lifecycle.get("state"), sample["state"])
            and _same(lifecycle.get("metadata"), metadata)
            and type(sample.get("frame")) is int and type(roster.get("frame")) is int
            and roster["frame"] == sample["frame"], reason)
    if entry["kind"] == "sample":
        require(lifecycle.get("ready") is True and lifecycle.get("transiting") is False, reason)
    require(sample.get("session") == f'{feed}:{entry["generation"]}' == hit["battle_id"]
            and sample.get("native_session") == hit["native_session"], "sample_session")
    observed = sample.get("observed_at")
    require(clock_number(observed) and observed <= wall, "invalid_sample_time")
    if previous is None:
        require(observed >= ns_to_seconds(hit["started_ns"]), "stale_first_read")
    else:
        require(observed >= previous["observed_at"], "stale_publication")
    return sample


def check_roster(roster, previous_ids, events):
    """Only the pinned operator deploys. Its attached eagle stays off the field."""
    reason = "invalid_first_read" if previous_ids is None else "invalid_sample_read"
    entries = roster.get("entries")
    require(isinstance(entries, list) and len(entries) == 2
            and all(isinstance(row, dict) and isinstance(row.get("cid"), str)
                    and type(row.get("unique_id")) is int and 0 < row["unique_id"] <= 0xffffffff
                    and row.get("is_predefined") is False and _same(row.get("player_side"), 0)
                    for row in entries), reason)
    team = {row["cid"]: row for row in entries}
    require(set(team) == {ACTOR, EAGLE}, reason)
    actor, eagle = team[ACTOR], team[EAGLE]
    uid, token_uid = actor["unique_id"], eagle["unique_id"]
    require(actor.get("is_token") is False and eagle.get("is_token") is True
            and all(key in actor and actor[key] is None for key in ("host_key", "host_uid"))
            and eagle.get("host_key") == ACTOR and _same(eagle.get("host_uid"), uid)
            and uid != token_uid and (previous_ids is None or previous_ids == (uid, token_uid)), reason)
    deployed = any(item["kind"] == "character_born" for item in events)
    require(roster.get("present_known") is True and _same(roster.get("local_player_side"), 0)
            and _same(roster.get("present_unique_ids"), [uid] if deployed else []), reason)
    return uid, token_uid


@dataclass
class PublicationOrder:
    """One native journal spans both battles. Unobserved requests may leave gaps."""
    request: int = 0
    sampling_serial: int = 0
    previous: dict | None = None

    def observe(self, point):
        reason = "invalid_sample_read"
        request = point.get("native_sample_request")
        require(point.get("retry", False) is False and isinstance(request, str)
                and re.fullmatch(r"[1-9][0-9]{0,19}", request)
                and self.request < int(request) <= 0xffffffffffffffff, reason)
        current = point["native_publication"]
        sampling = current.get("kind") == "sampling_checkpoint"
        if sampling:
            require(current["sample_request"] == request
                    and int(current["sampling_serial"]) > self.sampling_serial, reason)
            self.sampling_serial = int(current["sampling_serial"])
        else:
            require("sample_request" not in current and "sampling_serial" not in current, reason)

        # publication.js numbers publications independently of raw tickets.
        # A closed leave can be selected again, but cannot change in place.
        previous = self.previous
        if previous is not None:
            if current["token"] == previous["token"]:
                require(not sampling and _same(previous, current), reason)
            else:
                require(int(current["token"].split(":")[1]) > int(previous["token"].split(":")[1])
                        and int(current["closed_ticket"]) >= int(previous["closed_ticket"]) + (0 if sampling else 1)
                        and int(current["activity_begin"]) >= int(previous["activity_end"])
                        and current["sequence"] >= previous["sequence"] and current["epoch"] >= previous["epoch"],
                        reason)
        self.previous = current
        self.request = int(request)


def check_event_quality(point):
    """A clean drain cannot repair an unknown or unready physical mark."""
    require(isinstance(point, dict), "event_diagnostic")
    try:
        quality = NATIVE_PC_CONTRACT.normalize_quality(point)
    except ValueError as error:
        raise Refused("event_diagnostic") from error
    require(mitigation_ready(quality) and not quality["mitigation_unknown"]
            and point.get("skill_ready") is True and not quality["skill_unknown"]
            and not quality["shield_unknown"] and not quality["damage_unknown"]
            and not quality["engagement_unknown"] and point.get("engagement_unknown_sources") == []
            and point.get("error", True) is None and point.get("unknown_sources") == []
            and point.get("damage_settlement_unlocalized_unknown") is False
            and point.get("enemy_entry_ready") is True and point.get("enemy_entry_unknown") is False
            and point.get("character_lifecycle_ready") is True and point.get("source_character_uid_ready") is True
            and point.get("damage_settlement_failure_samples") == []
            and point.get("damage_settlement_source_issues") == []
            and point.get("damage_settlement_first_issue", True) is None, "event_diagnostic")


def check_physical_marks(sample, generation, before, after, drain, order):
    """The closing mark selects the publication consumed by this read."""
    for point in (before, after, drain):
        require(_native_pc_mark_binding_valid(sample, point) is True
                and point["native_generation"] == generation
                and type(point.get("sequence")) is int and type(point.get("epoch")) is int,
                "invalid_sample_read")
        try:
            NativeHookEventProbe._validated_publication_token(point)
        except RuntimeError as error:
            raise Refused("invalid_sample_read") from error
    order.observe(before)
    order.observe(after)
    # The drain references the selected publication without consuming a request.
    require(_same(after["native_publication"], drain["native_publication"]), "invalid_sample_read")


def check_publication_copy(sample, published):
    """Check every field copied by display_sample, including optional read evidence."""
    # observed_at was compared as an exact decimal before pairing the records.
    # The other three fields have dedicated display and lifecycle checks.
    copied = {k: v for k, v in sample.items() if k not in ("observed_at", "rows", "state", "sum_damage")}
    require(_same(copied, {k: published[k] for k in copied if k in published}), "publication_identity")


def check_publication_lifecycle(sample, published, previous, tail_expected):
    """BattleRuntime displays the statistics state, even while a terminal read awaits its tail."""
    terminal = sample["state"] == 3
    ended = published["statistics"].get("ended")
    require(type(ended) is bool and (not ended or terminal and not tail_expected)
            and published.get("lifecycle_state") == ("finalizing" if terminal else "playing")
            and type(published.get("state")) is int and published["state"] == (3 if ended else 2)
            and published.get("event_status") == ("finished" if ended else "recording"),
            "publication_lifecycle")
    if previous is not None and previous["lifecycle_state"] == "finalizing":
        require(terminal and previous["statistics"]["ended"] is ended, "publication_lifecycle")


def check_refresh_publication(sample, published, watermark):
    """A terminal refresh has its own counters but no new event watermark."""
    require(isinstance(sample.get("rows"), list)
            and _same(sample["rows"], published.get("native_rows"))
            and _same(sample["game_time"], watermark.get("game_time"))
            and all(key in sample and key in published and _same(sample[key], published[key])
                    for key in ("game_time", "global_total", "global_heal", "sum_damage")),
            "sample_publication_mismatch")


def check_last_sample(line, archive, sample):
    # Compare the exact timestamp separately. The ordinary JSON copy is also
    # used for the strictly typed history readback and cannot contain Decimal.
    last = archive.get("last_sample")
    require(isinstance(last, dict) and "observed_at" in last, "invalid_terminal_archive")
    observed = json.loads(line, parse_float=Decimal)["data"]["last_sample"]["observed_at"]
    require(clock_number(observed) and observed == sample["observed_at"]
            and _same(last, dict(sample, observed_at=last["observed_at"])), "invalid_terminal_archive")


def check_stream(raw, controller, root, summary, histories, timeline, expected_probe, exit_ns, profile="rc58",
                 *, native_ready_ns=None, replay_seed=SCENARIO_SEED):
    """Reconcile complete JSON lines, every drain, and every published revision."""
    hits, leaves = controller["rounds"], controller["sandbox_leaves"]
    scopes = [h["battle_id"] for h in hits]
    nkeys = [h["native_session"] for h in hits]
    require(len(scopes) == len(set(scopes)) == len(set(nkeys)) == len(leaves) == 2, "two_distinct_rounds")
    require(set(histories) == set(scopes), "history_set")
    require(len({h["hit_status"]["damage"]["battle"] for h in hits}) == 2, "betterbattle_scope_reuse")
    check_time = (root["birth_filetime"] - EPOCH) * 100
    pending_commands = {}
    for index, (hit, leave) in enumerate(zip(hits, leaves), 1):
        position = hit["boundary"]["offset"]
        require(type(position) is int and position > 0 and type(hit["started_ns"]) is int,
                "controller_boundary")
        pending_commands[position] = hit
        check_snapshot(hit, leave, replay_seed)
        require(hit["round"] == leave["round"] == index and check_time < hit["started_ns"]
                and hit["native_session"].startswith(f"{root['pid']}:{root['birth_filetime']}:"),
                "foreign_round")
        check_time = max(leave["status"]["mtime_ns"], leave["status"]["home_sync_s"] * 10**9)
    require(check_time < exit_ns, "exit_before_leave")
    require(raw.endswith(b"\n"), "truncated_journal")
    first_boundary = hits[0]["boundary"]["offset"]
    require(first_boundary < hits[1]["boundary"]["offset"], "controller_boundary")
    exit_seconds = ns_to_seconds(exit_ns)
    feed = pending_sample = pending_roster = None
    pending_refresh = False
    markers = {"metadata", "connected", "observer_ready", "native_pc_bootstrap",
               "lifecycle_summary", "stopped", "coverage_closed"}
    errors = {"failure", "error", "history_save_error", "archive_error",
              "observer_error", "observer_cleanup_error", "native_pc_bootstrap_error"}
    seen = {}
    offset, last_wall, event_seq, last_lifecycle, samples = 0, 0, 0, 0, 0
    previous, report = None, []
    roster_ids = None
    order = PublicationOrder()
    new_generation = True
    published_scopes = []
    events = []
    archived = None
    counts = {}
    first_pub = None
    active = False
    event_sample = event_mark = None
    terminal_info = counter_mark = None
    tail_expected = False
    observed_terminal, prior_archive, prefix_proof = None, None, None
    for line in raw.splitlines(keepends=True):
        start, offset = offset, offset + len(line)
        # A boundary is the start of the next line. Check only publications
        # already validated in the prefix, before consuming this line.
        if start in pending_commands:
            command = pending_commands.pop(start)
            prefix = command["boundary"]
            require(prefix["sessions"] == prefix["battles"] == published_scopes, "controller_boundary")
            require(last_wall <= ns_to_seconds(command["started_ns"]), "capture_after_command")
            if start == first_boundary:
                check_native_readiness(seen, controller["arkpie_ready"], root, sk5_candidate(profile), expected_probe)
                if native_ready_ns is not None:
                    require(native_ready_ns <= command["started_ns"], "ready_after_command")
        # Adjacent 100 ns ticks can share a float, including after the last command.
        msg = decode(line, exact_clocks=True)
        kind, x, wall = msg["kind"], msg["data"], msg["wall"]
        require(clock_number(wall) and last_wall <= wall < exit_seconds, "journal_time")
        last_wall = wall
        counts[kind] = counts.get(kind, 0) + 1
        require(kind not in errors, "journal_error")
        if kind in markers:
            require(kind not in seen, "duplicate_journal_marker")
            seen[kind] = x
        if kind == "lifecycle_summary":
            require(len(report) == 2 and "coverage_closed" not in seen, "lifecycle_summary")
            last = histories[scopes[-1]]
            expected = {k: last[k] for k in ("battle_id", "metadata", "event_status", "event_error", "statistics")}
            expected.update(state="ended", connection="disconnected", reason="capture_stopped")
            require(_same(x, expected), "lifecycle_summary")
        if kind == "coverage_closed":
            require("lifecycle_summary" in seen, "lifecycle_summary")
        # The controller waits for READY, freezes the journal, then starts replay.
        if kind == "connected":
            require(offset <= first_boundary, "connection_outside_boundary")
            check_connection(x, controller["arkpie_ready"], summary, root)
        if kind == "observer_game_init_ready":
            require(isinstance(x, dict) and type(x.get("pid")) is int and x["pid"] == root["pid"],
                    "wrong_ready_identity")
        if kind == "metadata":
            require(start == 0, "journal_metadata_order")
            check_capture_metadata(x, controller["arkpie_ready"], summary, wall, sk5_candidate(profile))
        # Both pinned SK-5 rounds share one uninterrupted feed. No segment
        # handoff is certified by this profile.
        require(kind != "event_capture_segment", "observation_feed")
        if kind == "lifecycle_header":
            require(feed is None and isinstance(x, dict) and isinstance(x.get("feed"), str)
                    and x["feed"].strip(), "observation_feed")
            feed = x["feed"]
        if kind == "lifecycle_observation":
            require("lifecycle_summary" not in seen, "lifecycle_summary")
            require(feed is not None and x.get("feed") == feed, "observation_feed")
            require(type(x["sequence"]) is int and x["sequence"] == last_lifecycle + 1, "lifecycle_gap")
            last_lifecycle = x["sequence"]
            require(pending_sample is None, "sample_publication_mismatch")
            if x["kind"] == "gap":
                require(not active, "gap_during_battle")
            n = len(report)
            require(type(x.get("generation")) is int, "drain_generation")
            if not x.get("events") and x.get("sample") is None:
                require(x["kind"] not in ("sample", "terminal"), "invalid_sample_read")
                require(x["generation"] == n + int(active or archived is not None), "drain_generation")
                continue
            require(n < 2 and archived is None and x["generation"] == n + 1, "drain_generation")
            hit = hits[n]
            if not active:
                require(start >= hit["boundary"]["offset"]
                        and wall >= ns_to_seconds(hit["started_ns"]), "stale_first_read")
            if x["kind"] in ("sample", "terminal"):
                pending_sample = physical_sample(x, hit, feed, wall, previous if active else None)
                pending_roster = x["roster"]
            else:
                require(x.get("sample") is None, "invalid_sample_read")
            if not x.get("events"):
                # The guard validates each clock internally. Without a drain the
                # read must also be at the very same point as the last mark.
                require(active and x["kind"] == "terminal" and x.get("events") is None
                        and observed_terminal is None and event_mark is not None
                        and _native_pc_mark_binding_valid(pending_sample, event_mark) is True
                        and all(_same(pending_sample.get(k), event_mark[k]) for k in ("frame", "game_time")),
                        "invalid_sample_read")
                pending_refresh = True
                event_sample = pending_sample
                continue
            evidence = x["events"]
            dr = evidence["drain"]
            require(dr["native_session"] == nkeys[n] and dr["native_process_pid"] == root["pid"]
                    and dr["native_generation"] == n + 1 and dr["native_stage_id"] == LEVEL,
                    "drain_binding")
            check_event_quality(dr)
            # Independent end records carry compact fences, not new physical marks.
            if x["kind"] in ("sample", "terminal"):
                check_event_quality(evidence.get("before"))
                check_event_quality(evidence.get("after"))
            require(not dr["retry"]
                    and dr.get("native_battle_start_events_complete", True) is True
                    and dr["hp_context_dropped"] == 0,
                    "event_diagnostic")
            require(observed_terminal is None, "events_after_terminal")
            try:
                if x['kind'] == 'end':
                    # End drains reuse the last physical sample and its marks.
                    require(active and x.get('sample') is None, 'invalid_sample_read')
                    sample = event_sample
                else:
                    require(x['kind'] in ('sample', 'terminal'), 'invalid_sample_read')
                    sample = pending_sample
                    check_physical_marks(sample, x['generation'], evidence['before'], evidence['after'], dr, order)
                seq = baseline_barrier(evidence['before'], sample, evidence['after'],
                                       contract=NATIVE_PC_CONTRACT)
                NATIVE_PC_CONTRACT.validate_binding(sample, dr)
                require(sample['native_session'] == nkeys[n] and all(
                    dr[k] == evidence['after'][k] for k in ('frame', 'game_time')), 'invalid_sample_read')
                if not active:
                    require(x['kind'] == 'sample' and dr['events'] == [], 'invalid_first_read')
                else:
                    require(not any(k.startswith("native_battle_start_") for k in dr), "unexpected_prefix")
            except (ValueError, KeyError, TypeError, AttributeError, ArithmeticError) as error:
                raise Refused('invalid_sample_read' if active else 'invalid_first_read') from error
            require(dr.get("source_build") == PC_2801_BUILD_ID, "wrong_source_build")
            retained = []
            if not active:
                # Retained events precede the first physical read. The previous
                # battle's acknowledged sequence persists, its clock does not.
                retained, prefix_proof = bound_prefix(x, nkeys[n], event_seq, prior_archive, seq)
                require(seq == event_seq + len(retained), 'drain_gap')
                event_clock = None
            require(dr["after"] == event_seq + len(retained), "drain_gap")
            for item in retained or dr["events"]:
                event_seq += 1
                require(type(item["sequence"]) is int and item["sequence"] == event_seq
                        and item["frame"] <= dr["frame"], "duplicate_or_out_of_order_event")
                event_clock = advance_event_clock(event_clock, item)
                events.append(item)
            require(seq == dr["sequence"] == dr["through"] == evidence["sequence"] == event_seq, "drain_boundary")
            # Events are bounded by the previous confirmed read. Advance to the
            # current read only after consuming them, including empty batches.
            event_clock = advance_event_clock(event_clock, evidence['after'])
            terminal_parts = [evidence[k] for k in ('before', 'after', 'drain')]
            if x['kind'] == 'terminal' and any('terminal_read_version' in part for part in terminal_parts):
                # Only a terminal physical read can defer the final ACK. A normal
                # sample advertising support does not imply that a tail exists.
                require(all(type(part.get('terminal_read_version')) is int
                            and part['terminal_read_version'] == 1 for part in terminal_parts),
                        'invalid_terminal_version')
                tail_expected = True
            boundary = evidence.get("terminal_boundary")
            # Version-specific evidence cannot be downgraded to a historical
            # fence by omitting just the enclosing protocol declaration.
            raw_terminal = evidence.get('terminal_raw_mark')
            is_tail = ('terminal_tail_version' in evidence or 'terminal_diagnostic' in evidence
                       or 'terminal_only' in dr or 'terminal_binding' in dr
                       or x['kind'] == 'end' and (
                           tail_expected or 'terminal_read_version' in dr
                           or dr.get('terminal_boundary') is not None)
                       or isinstance(raw_terminal, dict) and any(key in raw_terminal for key in (
                           'terminal_read_version', 'terminal_only')))
            if boundary is not None or is_tail:
                require(isinstance(boundary, dict) and x["kind"] == "end", "invalid_terminal_position")
                # A destroy fence is reusable only at the same guarded endpoint
                # as the final drain, just as for the production terminal tail.
                try:
                    # Raw destroy fences keep hook quiescence on the drain.
                    # Preserve any supplied fence value; never invent silence.
                    binding = dict(boundary)
                    binding.setdefault('active_hooks', dr.get('active_hooks'))
                    require(event_mark is not None and dr.get('active_hooks') == []
                            and type(dr.get('active')) is int and dr['active'] == 0
                            and _native_pc_mark_binding_valid(sample, binding) is True
                            and baseline_barrier(evidence['before'], sample, boundary,
                                                 contract=NATIVE_PC_CONTRACT) == seq
                            and boundary == evidence['after'], 'invalid_terminal_boundary')
                    if is_tail:
                        require(type(evidence.get('terminal_tail_version')) is int
                                and evidence['terminal_tail_version'] == 1, 'invalid_terminal_boundary')
                        # Check both representations. The nested watermark alone
                        # cannot certify a different published snapshot.
                        require(all(_same(previous[k], sample[k]) for k in (
                            'frame', 'game_time', 'session', 'native_session'))
                            and _same(previous['native_rows'], sample['rows']),
                            'invalid_terminal_boundary')
                        published_mark = previous['event_watermark']
                        require(all(type(published_mark.get(key)) is type(event_mark[key])
                                    and published_mark[key] == event_mark[key]
                                    for key in ('frame', 'game_time', 'sequence'))
                                and previous['frame'] == event_mark['frame'], 'invalid_terminal_boundary')
                        terminal_info = _verify_terminal_tail(x, event_mark, sample, previous, NATIVE_PC_CONTRACT)
                        counter_mark = event_mark
                    else:
                        _verify_terminal(boundary, event_mark, sample, NATIVE_PC_CONTRACT)
                        _verify_terminal_response(evidence, event_mark, sample, NATIVE_PC_CONTRACT)
                except (ValueError, KeyError, TypeError, AttributeError, ArithmeticError) as error:
                    raise Refused('invalid_terminal_boundary') from error
                observed_terminal = boundary
            event_sample, event_mark = sample, evidence['after']
            active = True
        elif kind == "published":
            n = len(report)
            require(active and n < 2 and archived is None, "publication_outside_round")
            require(terminal_info is None, "publication_after_terminal_tail")
            hit, leave = hits[n], leaves[n]
            st, mark = x["statistics"], x["event_watermark"]
            issued = ns_to_seconds(hit["started_ns"])
            require(hit["boundary"]["offset"] <= start and clock_number(x.get("observed_at"))
                    and issued < x["observed_at"] and issued < wall, "stale_publication")
            require(pending_sample is not None and type(pending_sample["observed_at"]) is type(x["observed_at"])
                    and pending_sample["observed_at"] == x["observed_at"]
                    and type(x["frame"]) is int and pending_sample["frame"] == x["frame"],
                    "sample_publication_mismatch")
            # Both normal reads and drain-free terminal refreshes reach this
            # point with the complete event prefix for this physical sample.
            roster_ids = check_roster(pending_roster, roster_ids, events)
            if pending_refresh:
                check_refresh_publication(pending_sample, x, mark)
                pending_refresh = False
            require(x["session"] == x["battle_id"] == st["session"] == st["adapter_session"] == scopes[n]
                    and x["native_session"] == nkeys[n], "publication_identity")
            check_publication_lifecycle(pending_sample, x, None if new_generation else previous, tail_expected)
            require(x["event_error"] is None
                    and _same(mark["frame"], x["frame"]) and _same(mark["sequence"], event_seq),
                    "publication_watermark")
            if new_generation:
                require(x["frame"] < DEPLOY_FRAME, "missing_pre_deploy_baseline")
                # publication_identity binds session and battle_id to the same scope.
                published_scopes.append(x["session"])
                revision = 0
                new_generation = False
            else:
                require(previous["frame"] <= x["frame"], "frame_reversal")
            revision += 1
            require(x["snapshot_revision"] == st["snapshot_revision"] == revision, "missing_revision")
            losses = [e for e in events if e["kind"] == "damage_settlement"]
            if losses and first_pub is None:
                first_pub = dict(offset=start, end=offset, wall=wall, observed_at=x["observed_at"])
                require(first_pub == hit["publication"] and _same(hit["frame"], x["frame"])
                        and hit.get("event_status") == x["event_status"]
                        and all(_same(point.get("game_time"), event_mark["game_time"])
                                for point in (hit, x, mark))
                        and _same(hit.get("event_watermark"), mark) and wall < ns_to_seconds(leave["issued_ns"]),
                        "first_hit_proof")
                if n == 0:
                    require(offset <= hits[1]["boundary"]["offset"], "controller_boundary")
            require(all(numeq(point.get("game_time"), event_mark["game_time"])
                        for point in (pending_sample, x, mark)),
                    "invalid_terminal_boundary" if pending_sample.get("state") == 3 else "publication_clock")
            require(numeq(st.get("game_time"), event_mark["game_time"]), "publication_clock")
            check_published_damage(x, pending_sample, losses)
            check_publication_copy(pending_sample, x)
            pending_sample = pending_roster = None
            previous = x
            samples += 1
        elif kind == "archive_ready":
            n = len(report)
            require(pending_sample is None, "sample_publication_mismatch")
            require(n < 2 and archived is None and active and first_pub is not None, "unexpected_archive")
            hit, leave = hits[n], leaves[n]
            require(ns_to_seconds(leave["issued_ns"]) <= wall, "archive_before_leave")
            losses = check_events(events, hit, leave, timeline if n == 0 else None, roster_ids[0])
            check_last_sample(line, x, event_sample)
            meta = x["metadata"]
            if tail_expected or 'terminal_read_version' in meta or terminal_info is not None:
                require(type(meta.get('terminal_read_version')) is int
                        and meta['terminal_read_version'] == 1 and terminal_info is not None,
                        'missing_or_invalid_terminal_tail')
                try:
                    _verify_terminal_archive(x, terminal_info, counter_mark, observed_terminal, event_sample)
                except (ValueError, KeyError, TypeError, AttributeError, ArithmeticError) as error:
                    raise Refused('invalid_terminal_archive') from error
            check_archive(x, histories[scopes[n]], previous, n + 1, root, hit, leave, losses, event_seq)
            archived = x
            active = False
        elif kind == "history_saved":
            n = len(report)
            require(archived is not None and x["battle_id"] == scopes[n] and x["written"] is True
                    and x["diagnostics"] == [], "history_not_saved")
            if not n:
                require(wall < ns_to_seconds(hits[1]["started_ns"]), "round_overlap")
            report.append(dict(round=n+1, samples=revision, sequence_first=events[0]["sequence"],
                               retained_source_prefix=prefix_proof,
                               sequence_last=events[-1]["sequence"], deploy_frame=events[3]["frame"],
                               hit_frame=losses[0]["frame"], hit_frames=[e["frame"] for e in losses],
                               first_publication_frame=hit["frame"], final_frame=previous["frame"],
                               observed_hits=len(losses), damage=DAMAGE * len(losses),
                               final_counter_verified=(terminal_info is None or not terminal_info['source_advanced']),
                               terminal_ack=(terminal_info is None or terminal_info['terminal_ack_confirmed']),
                               archive_readback=True,
                               coverage_start=archived["statistics"]["coverage_start"],
                               lifecycle_complete=True,
                               saved_before_exit_ms=round((exit_ns-float(wall)*1e9)/1e6, 3)))
            prior_archive = observed_terminal, archived["metadata"], nkeys[n]
            roster_ids = None
            observed_terminal = None
            event_sample = event_mark = None
            terminal_info = counter_mark = None
            tail_expected = False
            first_pub, archived, new_generation, events = None, None, True, []
        if "stopped" in seen:
            require(offset == len(raw), "trailing_journal_data")
    require(len(report) == 2 and not active and not archived, "incomplete_rounds")
    require(not pending_commands, "controller_boundary")
    require("stopped" in seen and last_wall == summary["ended_at"] and summary["samples"] == samples
            and counts.get("retry", 0) == summary["retries"] and "metadata" in seen
            and seen["connected"]["process_instance"] == summary["process_instance"], "capture_boundary")
    require(summary["last_sample"] == previous and "coverage_closed" in seen
            and _same(summary["final_statistics"], seen["coverage_closed"])
            and _same(seen["coverage_closed"], histories[scopes[1]]["statistics"]), "summary_readback")
    return report


def check_production_replay(raw):
    """Compare complete statistics and archives without reopening or discovering files."""
    try:
        replay_journal(io.StringIO(raw.decode("utf-8")))
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, ArithmeticError, RuntimeError) as error:
        raise Refused("journal_replay_mismatch") from error


def _audit(key, run_dir=None, run_root=None, profile="rc58"):
    pin = sk5_candidate(profile)
    require(type(key) is str and str(UUID(key)) == key, "invalid_run_id")
    require((run_dir is None) != (run_root is None), "one_root_required")
    d = Path(run_dir) if run_dir is not None else Path(run_root) / ("host-direct-normal-" + key)
    d = d.absolute()
    require(d.is_dir() and d.resolve(strict=True) == d, "unknown_run")
    files = Evidence(d)
    plan = files.obj("plan.json")
    host = files.obj("private/host-bootstrap.json")
    control = files.obj("coexistence-result.json", exact_clocks=True)
    require(plan["run_id"] == host["run_id"] == control["run_id"] == key
            and files.digests["plan.json"] == control["plan_sha256"], "plan_identity")
    co = plan["coexistence"]
    require("diagnostic" not in co and not (d / "scene-paired").exists()
            and co["variant"] == control["variant"] and co["variant"] in ("minimal", "statistics")
            and co["scenario_sha256"] == SCENARIO and co["candidate_sha256"] == pin["sha256"]
            and co["framework_sha256"] == FRAMEWORK, "unsupported_scenario")
    require(host["coexistence_controller_exit"] == 0 and not control["error"]
            and not control.get("cleanup_error") and control["capture_thread_stopped"] is True
            and control["capture_errors"] == [] and control["sandbox_leave_observed"] is True
            and control["framework_loader"]["success"] is True, "controller_incomplete")
    root = host["root"]
    require(root["in_copy"] is True and root["birth_filetime"] > EPOCH and root["exit_filetime"] > root["birth_filetime"]
            and all(root[k] == control["root"][k] for k in ("pid", "birth_filetime", "in_copy", "image")),
            "root_identity")
    exit_ns = (root["exit_filetime"] - EPOCH) * 100
    cap = "coexistence/capture/"
    raw = files.read(cap + "capture.jsonl")
    summary = files.obj(cap + "summary.json", exact_clocks=True)
    require(pinned_capture(summary, pin)
            and summary["pid"] == root["pid"] and summary["process_instance"] == [root["pid"], root["birth_filetime"]]
            and not summary["error"] and clock_number(summary.get("started_at"))
            and (root["birth_filetime"]-EPOCH)*100 < summary["started_at"]*1_000_000_000
            < summary["ended_at"]*1_000_000_000 < exit_ns,
            "production_capture")
    scenario = "coexistence/framework/scenario.json"
    scene_bytes = files.read(scenario)
    require(files.digests[scenario] == SCENARIO, "changed_scenario")
    scene = decode(scene_bytes)
    seed = scene["meta"].get("seed")
    check_framework_seeds(files.read(FRAMEWORK_LOG), root["pid"], seed)
    timeline = files.obj(cap + "first-timeline.json")
    check_replay_plan(scene, files.obj(cap + "first-operations.json"), timeline)
    archives = {}
    paths = list((d / HISTORY).glob("*.json"))
    require(len(paths) == 2, "history_count")
    for p in paths:
        arc = files.obj(HISTORY + "/" + p.name)
        bid = arc["battle_id"]
        require(p.stem == digest(bid.encode()) and bid not in archives, "history_binding")
        archives[bid] = arc
    # Both coordinator paths match READY.json against the controller receipt.
    # Only the native-first plan also pins the file timestamp.
    ready_ns = None
    if co.get("preload_order") == "native-first":
        ready_ns = (d / cap / "READY.json").stat().st_mtime_ns
        require(ns_to_seconds(ready_ns) >= summary["started_at"], "ready_before_capture")
    expected_probe = production_source(d, pin)
    rounds = check_stream(raw, control, root, summary, archives, timeline, expected_probe, exit_ns, profile,
                          native_ready_ns=ready_ns, replay_seed=seed)
    # Reopen after close. The stamps and recorded history_saved events must both
    # precede client shutdown. This does not assert persistence after power loss.
    evidence = [name for name in files.stamps
                if name.startswith(cap) or name in ("coexistence-result.json", FRAMEWORK_LOG)]
    require(all((root["birth_filetime"]-EPOCH)*100 < files.stamps[k] < exit_ns for k in evidence),
            "late_or_foreign_capture_file")
    # Keep specific SK-5 failures above. Replay cannot independently certify ACK transport.
    check_production_replay(raw)
    files.verify_unchanged()
    return dict(data_intact=True, run_id=key, scope="pinned_sk5_through_sandbox_leave",
                variant=co["variant"], samples=summary["samples"], rounds=rounds, digests=files.digests,
                capture_closed_before_exit_ms=round((exit_ns-files.stamps[cap+"summary.json"])/1e6, 3),
                normal_settlement_verified=False)


def audit(run_id: str, *, run_dir: Path | str | None = None, run_root: Path | str | None = None,
          profile: str = "rc58") -> dict:
    """Return a battle evidence report or raise ValueError with a fixed refusal code."""
    try:
        return _audit(run_id, run_dir, run_root, profile)
    except Refused:
        raise
    except (OSError, ValueError, KeyError, AttributeError, TypeError, IndexError, ArithmeticError, RecursionError):
        raise Refused("missing_or_invalid_evidence") from None


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id")
    roots = parser.add_mutually_exclusive_group(required=True)
    roots.add_argument("--run-dir", type=Path)
    roots.add_argument("--run-root", type=Path)
    args = parser.parse_args(argv)
    try:
        print(json.dumps(audit(args.run_id, run_dir=args.run_dir, run_root=args.run_root), sort_keys=True))
    except Refused as exc:
        print(json.dumps(dict(data_intact=False, reason=str(exc))))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
