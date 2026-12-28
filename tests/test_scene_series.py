"""Synthetic protocol cases only. These fixtures carry no real-client credit."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from uuid import UUID

from acceptance.local_runtime import scene_series as s


def pin_events(row):
    for event in row["lifecycle"]:
        row["raw"][f"lifecycle/{event['state']}.json"]["sha256"] = s.digest(event)


def sample(count=10, drills=True, *, offset=0, time_offset=None):
    action = dict(actor="unit", op="deploy", row=2, col=3, frame=10, direction="right")
    scene = dict(
        schema="arkdps.battle-realtime/1",
        start="automatic",
        speed=2,
        battle=dict(stage="fixture", finish={"kind": "natural"}, watch=None, actions=[action]),
    )
    fault = deepcopy(scene) if drills else None
    if fault:
        fault["battle"]["actions"].append(dict(actor="unit", op="skill", row=2, col=3, frame=20))
    entries = []
    pin = "b" * 64
    for i, kind in enumerate(s.cases(count, drills), 1):
        timeout = kind == "external_timeout"
        cfg = (
            fault
            if kind == "action_failure"
            else dict(scene, start="external")
            if timeout
            else scene
        )
        seq = offset + i
        clock = (offset if time_offset is None else time_offset) + i
        identity = str(UUID(int=seq))
        plan_id = str(UUID(int=100 + seq))
        birth = s.EPOCH + 1000 * clock
        wall = 100000 * clock
        ticket = dict(
            slot=f"run-{i:03}",
            case=kind,
            run=identity,
            host_run=plan_id,
            request=f"{seq:032x}",
            service=f"session-{seq:032x}",
            pid=18,
            birth=birth,
            exit=birth + 500,
            sent_ns=wall - 2000,
            reclaimed_ns=wall + 60000,
            stage="fixture",
            config=s.digest(cfg),
            speed=None if timeout else 2,
            frame=None if timeout else 100,
            command_sent=not timeout,
            action_ids=[str(UUID(int=1000 * seq + j)) for j in range(len(cfg["battle"]["actions"]))],
            submitted_ns=None if timeout else wall + 1500,
            product_validation="not_run",
            battle=0 if timeout else 1,
            outcome=None if timeout else "victory",
            execution={
                "action_failure": "scene_failed",
                "external_timeout": "external_not_ready",
            }.get(kind, "completed"),
            scenario_data="no_battle" if timeout else "recorded",
            external_validation="not_run",
            external_capture="not_started" if timeout else "not_requested",
            process_reclaimed=True,
            service_reclaimed=True,
            process_exit="clean",
            host_exit=0,
            actions=[],
            states=["ready", "failed", "reclaimed"] if timeout else list(s.STATES),
        )
        if not timeout:
            for j, (rid, source) in enumerate(zip(ticket["action_ids"], cfg["battle"]["actions"])):
                actual = dict(
                    source,
                    id=rid,
                    window=60,
                    optional=False,
                    observed=11 if not j else 81,
                    source=7 if not j else 0,
                    uid=7 if not j else 0,
                    submitted=10 if not j else 0,
                    state="confirmed" if not j else "unavailable",
                )
                if "direction" in source:
                    actual["direction"] = 1
                ticket["actions"].append(actual)
        events = [
            dict(
                schema="arkdps.lifecycle/1",
                seq=j,
                stage="fixture",
                run=identity,
                pid=18,
                birth_filetime=birth,
                state=state,
                wall_ns=wall + j * 1000,
                battle=ticket["battle"] if j > 2 else 0,
            )
            for j, state in enumerate(ticket["states"], 1)
        ]
        events[0].update(profile=pin, speed=2)
        events[-1].update(
            process_reclaimed=True,
            service_clean=True,
            host_run=plan_id,
            host_exit=0,
            root_exit="0x00000000",
            lossless=True,
            abnormal=[],
            launch_sha256=pin,
            wall_ns=wall + 60000,
        )
        if timeout:
            events[0]["start_by_ns"] = wall + 1999
            events[1].update(error="external_not_ready", retry=False)
        else:
            events[2]["frame"] = 0
            events[3].update(speed=2, frame=4)
            events[4].update(natural=True, frame=ticket["frame"])
            events[5]["outcome"] = "victory"
        ticket["lifecycle"] = events
        files = [
            "profile.json",
            "scene.json",
            "dispatched.json",
            "summary.json",
            "launch.json",
            "service/receipt.json",
            "host/plan.json",
            "host/attempt.json",
            "host/coexistence-result.json",
            "host/private/host-process-check.json",
            "host/private/host-bootstrap.json",
            "host/sdk-route-summary.json",
        ]
        if not timeout:
            files += ["capture/request.json", "capture/terminal.json", "result.json"]
        files += ["lifecycle/" + state + ".json" for state in ticket["states"]]
        ticket["raw"] = {
            p: dict(bytes=2, sha256=pin if p != "scene.json" else ticket["config"]) for p in files
        }
        pin_events(ticket)
        entries.append(ticket)
    return dict(
        schema="arkdps.scene-series-index/1",
        batch=str(UUID(int=999 + offset)),
        scene=scene,
        fault=fault,
        attempts=entries,
        input_sha256=s.digest(["input", offset]),
        report_sha256=s.digest(["report", offset]),
        environment=dict(
            client="test", resources="test", client_hash=pin, resource_sha256=pin, sources=pin
        ),
        first_failure="run-002" if drills else None,
        independent_runs_verified=True,
        product_validation="not_run",
        resets=["action_failure", "external_timeout"] if drills else [],
        counts=dict(
            dispatched=len(entries),
            started=len(entries) - int(drills),
            reclaimed=len(entries),
            failed=2 * int(drills),
            normal_completed=count,
            normal_planned=count,
            late_sdk=0,
        ),
    )


def load_sample(index, *, require_campaign=True):
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "index.json"
        data = json.dumps(index).encode()
        path.write_bytes(data)
        return s.load(path, sha256(data).hexdigest(), require_campaign=require_campaign)


def external_sample(count):
    index = sample(count, False)
    scene = index["scene"]
    scene["start"] = "external"
    for row in index["attempts"]:
        row["raw"]["scene.json"]["sha256"] = row["config"] = s.digest(scene)
        row["external_capture"] = "unknown"
        row["start_ns"] = row["submitted_ns"] - 2
        row["lifecycle"][0]["start_by_ns"] = row["start_ns"] + 50
        pin_events(row)
        marker = dict(action="start", pid=row["pid"], run=row["run"])
        row["raw"]["lifecycle/start.json"] = dict(bytes=25, sha256=s.digest(marker))
    return index


def conditional_sample(*, active=False):
    index = sample(10, False)
    scene = index["scene"]
    plan = scene["battle"]["actions"]
    plan[0]["frame"] = 4740
    skill = dict(
        actor="unit", op="ensure_skill" if active else "skill", row=2, col=3, frame=4750,
        when_enemy=dict(id="enemy_target", row=3, col=7, radius=3, interval=9),
    )
    plan.append(skill)
    for i, row in enumerate(index["attempts"], 1):
        row["raw"]["scene.json"]["sha256"] = row["config"] = s.digest(scene)
        row["lifecycle"][4]["frame"] = row["frame"] = 4800
        pin_events(row)
        row["actions"][0].update(frame=4740, submitted=4759, observed=4760)
        row["action_ids"].append(str(UUID(int=1000 * i + 1)))
        row["actions"].append(dict(
            deepcopy(skill), id=row["action_ids"][-1], window=60, optional=False, uid=7,
            state="already_active" if active else "confirmed", source=0 if active else 7,
            submitted=0 if active else 4761, observed=4761 if active else 4762,
            trigger=dict(frame=4761, enemy="enemy_target", uid=9, row=4, col=9),
        ))
    return index


class TestSeries(unittest.TestCase):
    def test_separate_denominators(self):
        r = s.review(sample())
        self.assertEqual(r["counts"]["dispatched"], 14)
        self.assertEqual(r["counts"]["started"], 13)
        self.assertEqual(r["counts"]["normal_completed"], 10)
        self.assertEqual(r["new_client_starts"], 0)
        self.assertTrue(r["continuous_ten"] and r["reset_coverage"])
        self.assertEqual(r["product_validation"], "not_run")
        brief = s.review(sample(count=1, drills=False))
        self.assertFalse(brief["continuous_ten"] or brief["reset_coverage"])

    def test_index_pin_and_duplicate_keys(self):
        with TemporaryDirectory() as tmp:
            p = Path(tmp) / "index.json"
            data = json.dumps(sample()).encode()
            p.write_bytes(data)
            s.load(p, sha256(data).hexdigest())
            with self.assertRaisesRegex(ValueError, "changed_index"):
                s.load(p, "a" * 64)
            data = b'{"value":1,"value":2}'
            p.write_bytes(data)
            with self.assertRaisesRegex(ValueError, "duplicate_key"):
                s.load(p, sha256(data).hexdigest())

    def test_required_campaign_does_not_accept_short_or_partial_exports(self):
        for series in (
            sample(9),
            sample(10, False),
            dict(sample(), schema="arkdps.scene-series-partial/1"),
        ):
            with self.assertRaises(ValueError):
                load_sample(series)
        self.assertTrue(load_sample(sample())["reset_coverage"])

    def test_external_start_pin_and_deadline(self):
        index = external_sample(1)
        row = index["attempts"][0]
        self.assertEqual(s.review(index)["counts"]["started"], 1)
        for update in (
            dict(start_ns=row["submitted_ns"] + 1),
            dict(start_ns=row["lifecycle"][0]["wall_ns"] - 1),
            dict(start_ns=True),
            dict(external_capture="recorded"),
        ):
            with self.subTest(update=update), self.assertRaisesRegex(ValueError, "wrong_external"):
                s.review(dict(index, attempts=[dict(row, **update)]))
        row["raw"]["lifecycle/start.json"]["sha256"] = s.digest(
            dict(action="start", pid=99, run=row["run"])
        )
        with self.assertRaisesRegex(ValueError, "wrong_external"):
            s.review(index)

    def test_external_request_must_be_submitted_before_deadline(self):
        index = external_sample(10)
        row = index["attempts"][0]
        deadline = row["lifecycle"][0]["start_by_ns"]
        row["submitted_ns"] = deadline - 1
        self.assertTrue(load_sample(index, require_campaign=False)["continuous_ten"])
        for delay in (0, 1):
            row["submitted_ns"] = deadline + delay
            with self.subTest(delay=delay), self.assertRaisesRegex(ValueError, "wrong_external_start"):
                load_sample(index, require_campaign=False)

    def test_explicit_opt_out_pins_the_same_start_event(self):
        index = external_sample(1)
        row = index["attempts"][0]
        marker = dict(action="start", pid=row["pid"], run=row["run"],
                      birth_filetime=row["birth"], without_recorder=True)
        row["raw"]["lifecycle/start.json"] = dict(bytes=90, sha256=s.digest(marker))
        row["external_capture"] = "not_requested"
        pin_events(row)
        with self.assertRaisesRegex(ValueError, "wrong_external"):
            s.review(index)
        row["lifecycle"][1]["no_recorder_sha256"] = s.digest(marker)
        pin_events(row)
        self.assertEqual(s.review(index)["counts"]["started"], 1)
        row["external_capture"] = "unknown"
        with self.assertRaisesRegex(ValueError, "wrong_external"):
            s.review(index)
        row["external_capture"] = "not_requested"
        row["lifecycle"][1]["no_recorder_sha256"] = s.digest(dict(marker, birth_filetime=888))
        pin_events(row)
        with self.assertRaisesRegex(ValueError, "wrong_external"):
            s.review(index)

    def test_no_external_signal_in_automatic_scene(self):
        index = sample(1, False)
        index["attempts"][0]["start_ns"] = 17
        with self.assertRaisesRegex(ValueError, "unexpected_external"):
            s.review(index)

    def test_no_reuse(self):
        for key in ("run", "host_run", "request", "birth", "service", "action_ids"):
            index = sample()
            rows = index["attempts"]
            rows[-1][key] = rows[0][key]
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "reused_"):
                s.review(index)

    def test_different_result_or_identity(self):
        for key, value in (
            ("stage", "other"),
            ("battle", 2),
            ("frame", 2),
            ("speed", 1),
            ("command_sent", False),
            ("process_reclaimed", False),
            ("service_reclaimed", False),
            ("actions", []),
            ("pid", True),
            ("config", "0" * 64),
            ("submitted_ns", 1),
            ("sent_ns", 0),
            ("slot", "run-099"),
        ):
            index = sample()
            index["attempts"][-1][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                s.review(index)

    def test_event_digest_rejects_silent_edits(self):
        index = sample(1, False)
        row = index["attempts"][0]
        row["lifecycle"][3]["frame"] += 1
        with self.assertRaisesRegex(ValueError, "missing_evidence"):
            s.review(index)

    def test_first_submission_may_equal_but_not_precede_battle_start(self):
        index = sample()
        row = index["attempts"][-1]
        started, running = row["lifecycle"][2:4]
        started["frame"], running["frame"] = 10, 13
        pin_events(row)
        self.assertTrue(load_sample(index)["continuous_ten"])
        for frame in (11, 12):
            started["frame"] = frame
            pin_events(row)
            with self.subTest(frame=frame), self.assertRaisesRegex(ValueError, "invalid_action_clock"):
                load_sample(index)

    def test_first_observation_without_submission_uses_battle_start(self):
        index = sample(1, False)
        row = index["attempts"][0]
        action = index["scene"]["battle"]["actions"][0]
        action["op"] = "observe"
        del action["direction"]
        row["raw"]["scene.json"]["sha256"] = row["config"] = s.digest(index["scene"])
        receipt = row["actions"][0]
        receipt.update(op="observe", submitted=0, source=0)
        del receipt["direction"]
        started, running = row["lifecycle"][2:4]
        started["frame"], running["frame"] = 11, 12
        pin_events(row)
        self.assertEqual(s.review(index)["counts"]["normal_completed"], 1)
        started["frame"] = 12
        pin_events(row)
        with self.assertRaisesRegex(ValueError, "invalid_action_clock"):
            s.review(index)

    def test_unavailable_requires_expired_window_and_no_submission_or_unit(self):
        index = sample()
        row = index["attempts"][1]
        failure = row["actions"][1]
        self.assertTrue(load_sample(index)["reset_coverage"])
        for update in (
            dict(observed=20),
            dict(observed=80),
            dict(submitted=21, source=7),
            dict(submitted=21),
            dict(source=7),
            dict(uid=7),
        ):
            row["actions"][1] = dict(failure, **update)
            with self.subTest(update=update), self.assertRaisesRegex(ValueError, "invalid_unavailable"):
                load_sample(index)

    def test_unconfirmed_requires_submission_and_full_confirmation_wait(self):
        index = sample()
        row = index["attempts"][1]
        failure = dict(row["actions"][1], state="unconfirmed", submitted=80, source=7, observed=98)
        row["actions"][1] = failure
        self.assertTrue(load_sample(index)["reset_coverage"])
        for update in (
            dict(submitted=0, source=0, observed=81),
            dict(submitted=0),
            dict(submitted=19),
            dict(submitted=81, observed=99),
            dict(source=0),
            dict(uid=7),
            dict(observed=97),
        ):
            row["actions"][1] = dict(failure, **update)
            with self.subTest(update=update), self.assertRaisesRegex(ValueError, "invalid_unconfirmed"):
                load_sample(index)

    def test_next_submission_must_follow_previous_observation(self):
        index = sample()
        deploy, skill = index["attempts"][1]["actions"]
        skill.update(state="unconfirmed", submitted=20, source=7, observed=38)
        deploy["observed"] = 19
        self.assertTrue(load_sample(index)["reset_coverage"])
        deploy["observed"] = 20
        with self.assertRaisesRegex(ValueError, "invalid_action_clock"):
            load_sample(index)

    def test_trigger_follows_previous_observation_through_submission_or_active_frame(self):
        for active in (False, True):
            index = conditional_sample(active=active)
            skill = index["attempts"][-1]["actions"][-1]
            self.assertTrue(load_sample(index, require_campaign=False)["continuous_ten"])
            for frame in (4750, 4760, 4762):
                skill["trigger"]["frame"] = frame
                with self.subTest(active=active, frame=frame), self.assertRaisesRegex(
                    ValueError, "invalid_trigger"
                ):
                    load_sample(index, require_campaign=False)
            del skill["trigger"]
            with self.subTest(active=active, missing=True), self.assertRaisesRegex(
                ValueError, "invalid_trigger"
            ):
                load_sample(index, require_campaign=False)

    def test_trigger_can_precede_submission_but_not_the_planned_frame(self):
        index = conditional_sample()
        deploy, skill = index["attempts"][-1]["actions"]
        deploy.update(submitted=4740, observed=4741)
        skill["trigger"]["frame"] = 4750
        self.assertTrue(load_sample(index, require_campaign=False)["continuous_ten"])
        skill["trigger"]["frame"] = 4749
        with self.assertRaisesRegex(ValueError, "invalid_trigger"):
            load_sample(index, require_campaign=False)

    def test_trigger_matches_planned_enemy_and_manhattan_radius(self):
        index = conditional_sample()
        row = index["attempts"][-1]
        skill = row["actions"][-1]
        for update in (
            dict(enemy="enemy_other"), dict(uid=0), dict(uid=True), dict(col=10),
            dict(row=True), dict(col=9.0), dict(frame=4761.0),
        ):
            row["actions"][-1] = dict(skill, trigger=dict(skill["trigger"], **update))
            with self.subTest(update=update), self.assertRaisesRegex(ValueError, "invalid_trigger"):
                load_sample(index, require_campaign=False)

    def test_trigger_condition_must_match_the_plan(self):
        index = conditional_sample()
        skill = index["attempts"][-1]["actions"][-1]
        skill["when_enemy"]["radius"] = 4
        with self.assertRaisesRegex(ValueError, "wrong_condition"):
            load_sample(index, require_campaign=False)
        del skill["when_enemy"]
        with self.assertRaisesRegex(ValueError, "wrong_condition"):
            load_sample(index, require_campaign=False)

    def test_trigger_requires_a_valid_skill_condition(self):
        index = conditional_sample()
        scene = index["scene"]
        row = index["attempts"][0]
        deploy, skill = row["actions"]
        deploy["trigger"] = skill["trigger"]
        with self.assertRaisesRegex(ValueError, "unexpected_trigger"):
            s.validate_actions(scene, row)
        del deploy["trigger"]
        condition = skill["when_enemy"]
        for update in (
            dict(id=""), dict(row=False), dict(col=-1), dict(radius=129),
            dict(radius=True), dict(interval=0), dict(interval=61),
        ):
            scene["battle"]["actions"][-1]["when_enemy"] = skill["when_enemy"] = dict(
                condition, **update
            )
            with self.subTest(update=update), self.assertRaisesRegex(ValueError, "wrong_condition"):
                s.validate_actions(scene, row)

    def test_failed_conditional_skill_has_no_exported_trigger(self):
        index = sample()
        row = index["attempts"][1]
        skill = row["actions"][-1]
        condition = dict(id="enemy_target", row=3, col=7, radius=0)
        index["fault"]["battle"]["actions"][-1]["when_enemy"] = skill["when_enemy"] = condition
        row["raw"]["scene.json"]["sha256"] = row["config"] = s.digest(index["fault"])
        self.assertTrue(load_sample(index)["reset_coverage"])
        skill.update(state="unconfirmed", submitted=20, observed=38, source=7)
        self.assertTrue(load_sample(index)["reset_coverage"])
        skill["trigger"] = dict(frame=20, enemy="enemy_target", uid=9, row=3, col=7)
        with self.assertRaisesRegex(ValueError, "unexpected_trigger"):
            load_sample(index)

    def test_only_submitted_operations_can_be_unconfirmed(self):
        index = sample(1, False)
        row = index["attempts"][0]
        scene = index["scene"]
        receipt = row["actions"][0]
        receipt.update(state="unconfirmed", observed=29, uid=0)
        self.assertEqual(s.validate_actions(scene, row), [receipt["id"]])
        scene["battle"]["actions"][0]["op"] = receipt["op"] = "observe"
        del scene["battle"]["actions"][0]["direction"], receipt["direction"]
        with self.assertRaisesRegex(ValueError, "invalid_unconfirmed"):
            s.validate_actions(scene, row)

    def test_unrelated_unit_or_operation(self):
        for update in (
            dict(state="confirmed", submitted=21, uid=99, source=99),
            dict(state="confirmed", submitted=21, uid=7, source=90),
            dict(state="unconfirmed", submitted=21, source=99),
            dict(state="unavailable", submitted=81),
            dict(source=True),
        ):
            index = sample()
            row = index["attempts"][1]
            row["actions"][1].update(update)
            with self.subTest(update=update), self.assertRaises(ValueError):
                s.validate_actions(index["fault"], row)

    def test_automatic_has_no_external_claim(self):
        index = sample(1, False)
        index["attempts"][0]["external_capture"] = "passed"
        with self.assertRaises(ValueError):
            s.review(index)

    def test_event_gaps_and_late_action(self):
        for field, value in (
            ("submitted", 71),
            ("observed", 9),
            ("source", 0),
            ("actor", "other"),
            ("optional", True),
            ("state", "unconfirmed"),
            ("id", "other"),
            ("direction", 3),
        ):
            index = sample()
            index["attempts"][0]["actions"][0][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                s.review(index)
        for key, value in (
            ("run", "other"),
            ("pid", 33),
            ("birth_filetime", 0),
            ("seq", 9),
            ("state", "failed"),
            ("wall_ns", 1),
            ("natural", False),
            ("battle", 0),
        ):
            index = sample()
            index["attempts"][0]["lifecycle"][4][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                s.review(index)

    def test_failed_or_missing_drill_cannot_be_credited(self):
        for mutation in (
            lambda r: r[1]["actions"].reverse(),
            lambda r: r[1].update(execution="completed"),
            lambda r: r[2].update(execution="scene_failed"),
            lambda r: r[3].update(command_sent=True),
            lambda r: r[3]["lifecycle"][1].update(error="catalog_timeout"),
            lambda r: r[3]["lifecycle"][0].update(start_by_ns=10**12),
            lambda r: r[3]["lifecycle"][1].update(retry=True),
            lambda r: r[3]["raw"].update(
                {"capture/request.json": {"bytes": 5, "sha256": "1" * 64}}
            ),
            lambda r: r[4]["raw"].pop("capture/terminal.json"),
            lambda r: r.pop(),
        ):
            index = sample()
            mutation(index["attempts"])
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                s.review(index)

    def test_no_relabel_or_false_count(self):
        for key, value in (
            ("first_failure", None),
            ("resets", []),
            ("independent_runs_verified", False),
            ("product_validation", "passed"),
            ("fault", None),
        ):
            with self.subTest(key=key), self.assertRaises(ValueError):
                s.review(dict(sample(), **{key: value}))
        for count in (False, 0, -1, 31, 0.1):
            with self.assertRaises(ValueError):
                s.cases(count, False)
        index = sample()
        index["counts"]["normal_completed"] = 11
        with self.assertRaises(ValueError):
            s.review(index)

    def test_late_sdk_stays_visible(self):
        index = sample()
        entry = index["attempts"][0]
        entry.update(process_exit="late_sdk_exit", host_exit=1)
        end = entry["lifecycle"][-1]
        end.update(lossless=False, abnormal=[dict(pid=52, exit_code_hex="0xC0000005")], host_exit=1)
        index["counts"]["late_sdk"] = 1
        pin_events(entry)
        self.assertFalse(s.review(index)["all_lossless"])
        end["abnormal"][0]["pid"] = entry["pid"]
        pin_events(entry)
        with self.assertRaises(ValueError):
            s.review(index)


class TestSeriesPair(unittest.TestCase):
    def test_each_claim_has_its_own_denominator(self):
        ordinary = sample(10, False)
        recovery = sample(1, True, offset=22)
        pair = s.review_pair(ordinary, recovery)
        self.assertEqual(pair["continuous"]["counts"]["started"], 10)
        self.assertFalse(pair["continuous"]["reset_coverage"])
        self.assertEqual(pair["recovery"]["counts"]["started"], 4)
        self.assertEqual(pair["recovery"]["counts"]["failed"], 2)
        self.assertFalse(pair["recovery"]["continuous_ten"])
        self.assertEqual(pair["new_client_starts"], 0)

    def test_no_stitching_short_or_interrupted_series(self):
        valid = sample(1, True, offset=22)
        for ordinary in (sample(9, False), sample(10), dict(sample(10, False), schema="partial")):
            with self.assertRaises(ValueError):
                s.review_pair(ordinary, valid)
        for recovery in (sample(1, False, offset=22), dict(valid, schema="arkdps.scene-series-partial/1")):
            with self.assertRaises(ValueError):
                s.review_pair(sample(10, False), recovery)

    def test_reject_cross_series_identity_reuse(self):
        normal = sample(10, False)
        recovery = sample(1, True, offset=22)
        for field in ("batch", "report_sha256", "input_sha256"):
            with self.assertRaisesRegex(ValueError, "same_series"):
                s.review_pair(normal, dict(recovery, **{field: normal[field]}))
        for field in ("request", "service"):
            changed = deepcopy(recovery)
            changed["attempts"][0][field] = normal["attempts"][0][field]
            with self.assertRaisesRegex(ValueError, "reused_" + field):
                s.review_pair(normal, changed)
        old_action = normal["attempts"][0]["action_ids"][0]
        changed = deepcopy(recovery)
        changed["attempts"][0]["action_ids"][0] = old_action
        changed["attempts"][0]["actions"][0]["id"] = old_action
        with self.assertRaisesRegex(ValueError, "reused_action"):
            s.review_pair(normal, changed)

    def test_setup_and_serial_execution(self):
        ordinary = sample(10, False)
        experiment = sample(1, True, offset=22)
        for key in ("client", "resources", "sources"):
            changed = deepcopy(experiment)
            changed["environment"][key] = "a" * 64
            with self.assertRaisesRegex(ValueError, "different_setup"):
                s.review_pair(ordinary, changed)
        with self.assertRaisesRegex(ValueError, "overlapping_series"):
            s.review_pair(ordinary, sample(1, True, offset=22, time_offset=6))
        before = sample(1, True, offset=1)
        after = sample(10, False, offset=22)
        self.assertTrue(s.review_pair(after, before)["recovery"]["reset_coverage"])
