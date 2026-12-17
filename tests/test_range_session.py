"""Exercise the external session contract with no game, privilege request or collector."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from acceptance.local_runtime import range_session as api


class TestSession(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        (self.root / "integration").mkdir()
        for mod in ("scene_batch", "series_index", "scene_follow", "scene_series"):
            (self.root / "integration" / f"{mod}.py").touch()
        self.scene = self.root / "example.json"
        self.out = self.root / "local test"
        api.write(self.scene, {"start": "external"})
        self.session = api.Session(self.root, self.out)
        self.batch = str(uuid4())

    def prepare(self, count=1):
        self.session.batch.mkdir(parents=True)
        api.write(self.session.batch / "batch-input.json",
                  dict(batch=self.batch, cases=["normal"] * count, client="2.8.01", count=count,
                       scene=api.read(self.scene), fault=None))

    def test_no_controller_or_unknown_count(self):
        with self.assertRaisesRegex(ValueError, "range_not_installed"):
            api.Session(self.root / "integration", self.out)
        for count in (True, -1, 31):
            with self.assertRaisesRegex(ValueError, "invalid_count"):
                self.session.execute(self.scene, "2.8.01", count)
        self.assertFalse(self.out.exists())

    def test_no_reuse(self):
        self.out.mkdir()
        with patch.object(api.subprocess, "run") as call:
            with self.assertRaises(FileExistsError):
                self.session.execute(self.scene, "2.8.01")
            call.assert_not_called()

    def test_only_complete_receipts_are_published(self):
        path = self.root / "answer.json"
        with patch.object(api.os, "fsync", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                api.write(path, {"ok": False})
        self.assertFalse(path.exists())
        api.write(path, {"ok": True})
        with self.assertRaises(FileExistsError):
            api.write(path, {"ok": False})
        self.assertEqual(api.read(path), {"ok": True})
        self.assertFalse(list(self.root.glob("*.partial")))

    def test_failed_command_is_not_retried(self):
        with patch.object(api.subprocess, "run", return_value=Mock(returncode=1)) as call:
            result = self.session.execute(self.scene, "2.8.01")
            self.assertEqual(call.call_count, 1)
            self.assertIn("integration.scene_batch", call.call_args.args[0])
            self.assertEqual(result["state"], "no_closed_batch")
            self.assertEqual(api.read(self.session.report), result)
            self.assertFalse(result["retry"])
        with self.assertRaisesRegex(ValueError, "batch_unavailable"):
            self.session.wait_batch()

    def test_closed_window_has_specific_result_without_creating_a_slot(self):
        def inactive(*args, **opts):
            opts["stdout"].write(b'{"schema":"arkdps.scene-batch-error/1","error":"executor_missing","retry":false}\n')
            return Mock(returncode=1)

        with patch.object(api.subprocess, "run", side_effect=inactive) as run:
            result = self.session.execute(self.scene, "2.8.01")
            self.assertEqual(result["error"], "executor_missing")
            self.assertFalse(result["retry"])
            self.assertFalse(self.session.batch.exists())
            self.assertEqual(api.read(self.session.report), result)
            run.assert_called_once()

    def test_no_unstructured_text_in_controller_code(self):
        for i, value in enumerate((None, {}, {"retry": True, "error": "not_final"},
                                   {"retry": False, "error": "details / private/path"})):
            log = self.root / f"case{i}.log"
            data = dict(value, schema="arkdps.scene-batch-error/1") if value else value
            log.write_bytes(b"private\n" + json.dumps(data).encode())
            self.assertIsNone(api.controller_error(log))

    def test_input_binding(self):
        self.prepare()
        self.assertEqual(self.session.wait_batch(), self.batch)
        for batch, slot in ((str(uuid4()), 1), (self.batch, 2), (self.batch, True)):
            with self.assertRaisesRegex(ValueError, "unknown_slot"):
                self.session.slot(batch, slot)
        self.assertEqual(self.session.slot(self.batch, 1).name, "run-001")
        with self.assertRaisesRegex(ValueError, "duplicate_key"):
            api.decode(b'{"a":1,"a":2}')

    def test_batch_wait_deadline_does_not_create_or_launch_anything(self):
        with patch.object(api.time, "monotonic", side_effect=[10, 11]), patch.object(api.subprocess, "run") as run:
            with self.assertRaisesRegex(ValueError, "batch_wait_timeout"):
                self.session.wait_batch(timeout=1)
            run.assert_not_called()
        self.assertFalse(self.out.exists())

    def test_lookup_uses_run_even_when_battle_numbers_repeat(self):
        self.prepare(count=2)
        runs = [str(uuid4()), str(uuid4())]
        for number, run in enumerate(runs, 1):
            slot = self.session.slot(self.batch, number)
            slot.mkdir()
            api.write(slot / "dispatched.json", dict(batch=self.batch, run=run))
        events = [dict(run=runs[1], state=state, battle=battle)
                  for state, battle in (("ready", 0), ("requested", 0), ("started", 1), ("running", 1))]
        with patch.object(self.session, "status", return_value=events) as status:
            self.assertEqual(self.session.lookup(self.batch, runs[1], 1), events)
            status.assert_called_once_with(self.batch, 2)
            for wrong in (0, True, -1, 2):
                with self.subTest(battle=wrong), self.assertRaisesRegex(ValueError, "wrong_battle"):
                    self.session.lookup(self.batch, runs[1], wrong)
            for wrong in (runs[0], str(uuid4())):
                with self.assertRaisesRegex(ValueError, "wrong_run"):
                    self.session.lookup(self.batch, wrong, 1)
            status.return_value = events[:1] + [dict(run=runs[1], state="failed", battle=0)]
            self.assertEqual(self.session.lookup(self.batch, runs[1], 0), status.return_value)
            with self.assertRaisesRegex(ValueError, "wrong_battle"):
                self.session.lookup(self.batch, runs[1], 1)

    def test_lookup_rejects_mixed_or_wrong_dispatch(self):
        self.prepare()
        run = str(uuid4())
        home = self.session.slot(self.batch, 1)
        home.mkdir()
        api.write(home / "dispatched.json", dict(batch=self.batch, run=run))
        events = [dict(run=run, state="started", battle=1), dict(run=run, state="running", battle=2)]
        with patch.object(self.session, "status", return_value=events):
            with self.assertRaisesRegex(ValueError, "wrong_battle"):
                self.session.lookup(self.batch, run, 1)
            with self.assertRaisesRegex(ValueError, "wrong_dispatch"):
                self.session.lookup(str(uuid4()), run, 1)

    def test_duplicate_run_does_not_pick_the_first_slot(self):
        self.prepare(count=2)
        run = str(uuid4())
        for number in (1, 2):
            home = self.session.slot(self.batch, number)
            home.mkdir()
            api.write(home / "dispatched.json", dict(batch=self.batch, run=run))
        with patch.object(self.session, "status") as status:
            with self.assertRaisesRegex(ValueError, "wrong_run"):
                self.session.lookup(self.batch, run, 0)
            status.assert_not_called()

    def test_cli_rejects_foreign_identity_with_a_machine_readable_error(self):
        self.prepare()
        result = subprocess.run(
            [sys.executable, "-B", "-m", "acceptance.local_runtime.range_session",
             "--controller", self.root, "--output", self.out, "status",
             "--batch", self.batch, "--run", str(uuid4()), "--battle", "1"],
            capture_output=True, check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(api.decode(result.stdout), dict(error="wrong_run", retry=False))
        self.assertFalse(self.session.report.exists())

    def test_start_once_only_for_matching_ready(self):
        self.prepare()
        event = dict(state="ready", pid=7, birth_filetime=20, run="new", battle=0, start_by_ns=100)
        with patch.object(self.session, "status", return_value=[event]), patch.object(self.session, "checked") as call:
            with self.assertRaisesRegex(ValueError, "not_awaiting_start"):
                self.session.start(self.batch, 1, dict(event, pid=70))
            call.assert_not_called()
            target = self.session.slot(self.batch, 1) / "lifecycle/start.json"
            target.parent.mkdir(parents=True)
            api.write(target, dict(action="start", run="new", pid=7))
            call.return_value = json.dumps(dict(run="new", request_sha256=api.sha(target))).encode()
            self.assertEqual(self.session.start(self.batch, 1, event)["run"], "new")
            self.assertEqual(call.call_count, 1)
            self.assertIn("start", call.call_args.args)
            self.assertNotIn("--without-recorder", call.call_args.args)

    def test_only_explicit_opt_out_with_bound_receipt(self):
        self.prepare()
        ready = dict(state="ready", pid=7, birth_filetime=20, run="new", battle=0, start_by_ns=100)
        marker = dict(action="start", run="new", pid=7, without_recorder=True, birth_filetime=20)
        path = self.session.slot(self.batch, 1) / "lifecycle/start.json"
        path.parent.mkdir(parents=True)
        api.write(path, marker)
        with patch.object(self.session, "status", return_value=[ready]), patch.object(self.session, "checked") as call:
            for flag in (1, "true", None):
                with self.assertRaisesRegex(ValueError, "invalid_recorder_mode"):
                    self.session.start(self.batch, 1, ready, without_recorder=flag)
            call.assert_not_called()
            call.return_value = json.dumps(dict(run="new", request_sha256=api.sha(path))).encode()
            self.session.start(self.batch, 1, ready, without_recorder=True)
            self.assertIn("--without-recorder", call.call_args.args)
            with self.assertRaisesRegex(ValueError, "wrong_start_receipt"):
                self.session.start(self.batch, 1, ready)
            self.assertEqual(call.call_count, 2)

    def check_closed_execution(self, partial, exit_code, expected, *, error=None, failed=False,
                               fault=None, failed_drill=None):
        failures = ["run-002", "run-004"] if fault else []
        if partial or failed:
            failures.append("run-001")
        if failed_drill:
            failures.append(failed_drill)
        failures.sort()
        first = failures[0] if failures else None
        finished = 5 if fault else int(not partial)
        counts = dict(normal_completed=int(not partial and not failed), normal_planned=1,
                      failed=len(failures), reclaimed=finished, dispatched=finished)
        attempts = []

        def fake_controller(args, **options):
            self.assertIn("integration.scene_batch", args)
            self.assertFalse(options["check"])
            self.session.batch.mkdir()
            scene = Path(args[args.index("run") + 2])
            drill = Path(args[args.index("--fault") + 1]) if fault else None
            if fault:
                self.assertEqual(scene, self.out / "scene.json")
                self.assertEqual(drill, self.out / "fault.json")
            cases = (["baseline", "action_failure", "recovery", "external_timeout"] if fault else []) + ["normal"]
            api.write(self.session.batch / "batch-input.json",
                      dict(batch=self.batch, cases=cases, client="2.8.01", count=1,
                           scene=api.read(scene), fault=api.read(drill) if drill else None))
            closed = dict(schema="arkdps.scene-batch/2", batch=self.batch, first_failure=first, failures=failures,
                          all_normal_completed=not partial and not failed,
                          drills_verified=bool(fault) and not failed_drill,
                          successful=counts["normal_completed"], reclaimed=counts["reclaimed"])
            scenes = [{"home": f"run-{slot:03}"} for slot in range(1, counts["reclaimed"] + 1)]
            api.write(self.session.batch / "batch.json", dict(closed, scenes=scenes))
            for item, case in zip(scenes, cases):
                home = item["home"]
                timeout = case == "external_timeout"
                execution = "scene_failed" if home in failures else "completed"
                frame = None if timeout else 4377
                fields = dict(case=case, run=str(uuid4()), pid=7620 + len(attempts),
                              execution="external_not_ready" if timeout else execution,
                              outcome=None if timeout else "victory")
                result = dict(home=home, final_frame=frame, **fields)
                options["stdout"].write(f"begin {home} {case}\n".encode() + json.dumps(result).encode() + b"\n")
                attempts.append(dict(slot=home, frame=frame, **fields))
            if error:
                line = dict(schema="arkdps.scene-batch-error/1", error=error, retry=False)
                options["stdout"].write(json.dumps(line).encode() + b"\n")
            elif not partial:
                options["stdout"].write(json.dumps(closed).encode() + b"\n")
            return Mock(returncode=exit_code)

        def fake_reader(module, *args):
            if "--export" in args:
                api.write(self.session.index, dict(
                    batch=self.batch, schema="arkdps.scene-series-" + ("partial/1" if partial else "index/1"),
                    fault=api.read(fault) if fault else None, attempts=attempts, counts=counts, first_failure=first,
                    report_sha256=api.sha(self.session.batch / "batch.json"),
                    product_validation="not_run",
                ))
            if module == "scene_series" and (failed or failed_drill):
                raise subprocess.CalledProcessError(2, module, stderr=b"incomplete_scene")
            return api.sha(self.session.index).encode()

        with patch.object(api.subprocess, "run", side_effect=fake_controller) as call, patch.object(
            self.session, "checked", side_effect=fake_reader
        ) as checked:
            answer = self.session.execute(self.scene, "2.8.01", fault=fault)
            self.assertEqual(call.call_count, 1)
            self.assertEqual(checked.call_count, 2 if partial or failed or failed_drill else 3)
            self.assertEqual(checked.call_args_list[1].args,
                             ("series_index", self.session.batch, "--verify", self.session.index))
            self.assertEqual(api.read(self.session.report), answer)
            self.assertEqual(answer["state"], expected)
            self.assertEqual(answer["batch"], self.batch)
            self.assertEqual(answer["exit_code"], exit_code)
            self.assertEqual(answer["index_sha256"], api.sha(self.session.index))
            self.assertFalse(answer["retry"])
            return answer

    def test_completed_export(self):
        self.check_closed_execution(False, 0, "completed")

    def test_closed_partial_export(self):
        self.check_closed_execution(True, 1, "interrupted")

    def test_complete_index_cannot_mask_controller_failure(self):
        self.check_closed_execution(False, 1, "controller_failed")
        with patch.object(self.session, "checked", return_value=api.sha(self.session.index).encode()):
            review = self.session.verify(api.sha(self.session.index))
        self.assertEqual(review["state"], "controller_failed")
        self.assertEqual(review["exit_code"], 1)

    def test_normal_required_action_failure_keeps_verified_summary(self):
        self.scene = self.root / "required.json"
        api.write(self.scene, dict(start="automatic", battle=dict(actions=[
            dict(op="skill", frame=480, window=6, optional=False),
        ])))
        report = self.check_closed_execution(False, 1, "controller_failed", failed=True)
        pin = report["index_sha256"]
        with patch.object(self.session, "checked", return_value=pin.encode()) as check:
            review = self.session.verify(pin)
            check.assert_called_once_with("series_index", self.session.batch, "--verify", self.session.index)
        for result in (report, review):
            self.assertEqual(result["state"], "controller_failed")
            self.assertEqual(result["exit_code"], 1)
            self.assertEqual(result["batch"], self.batch)
            self.assertEqual(result["first_failure"], "run-001")
            self.assertEqual(result["counts"]["failed"], 1)
            self.assertEqual(result["counts"]["reclaimed"], 1)
        with patch.object(self.session, "checked", side_effect=subprocess.CalledProcessError(1, "series_index")):
            with self.assertRaises(subprocess.CalledProcessError):
                self.session.verify(pin)

    def test_zero_exit_still_requires_successful_normal_rounds(self):
        with self.assertRaises(subprocess.CalledProcessError):
            self.check_closed_execution(False, 0, "completed", failed=True)
        self.assertEqual(api.read(self.session.report)["state"], "export_failed")

    def drill_inputs(self):
        self.scene.write_bytes(api.encode(dict(start="automatic", speed=2)))
        fault = self.root / "fault.json"
        api.write(fault, dict(start="automatic", speed=2, actions=["skill"]))
        return fault

    def test_failed_recovery_keeps_first_failure_even_when_last_normal_round_passes(self):
        report = self.check_closed_execution(False, 1, "controller_failed", fault=self.drill_inputs(),
                                             failed_drill="run-003")
        pin = report["index_sha256"]
        with patch.object(self.session, "checked", return_value=pin.encode()) as check:
            review = self.session.verify(pin)
            check.assert_called_once_with("series_index", self.session.batch, "--verify", self.session.index)
        for result in (report, review):
            self.assertEqual(result["state"], "controller_failed")
            self.assertEqual(result["exit_code"], 1)
            self.assertEqual(result["batch"], self.batch)
            self.assertEqual(result["first_failure"], "run-002")
            self.assertEqual(result["counts"]["normal_completed"], 1)
            self.assertEqual(result["counts"]["failed"], 3)
            self.assertEqual(result["counts"]["reclaimed"], 5)

    def test_zero_exit_still_requires_successful_drills(self):
        with self.assertRaises(subprocess.CalledProcessError):
            self.check_closed_execution(False, 0, "completed", fault=self.drill_inputs(), failed_drill="run-001")
        self.assertEqual(api.read(self.session.report)["state"], "export_failed")

    def test_expected_drill_failures_do_not_explain_a_nonzero_exit(self):
        report = self.check_closed_execution(False, 1, "controller_failed", fault=self.drill_inputs())
        pin = report["index_sha256"]
        with patch.object(self.session, "checked", return_value=pin.encode()) as check:
            self.assertEqual(self.session.verify(pin)["state"], "controller_failed")
            self.assertEqual(check.call_args.args, ("scene_series", self.session.index, "--sha256", pin))

    def test_recheck_binds_raw_inputs_to_request_even_with_noncanonical_json(self):
        self.scene.write_bytes(b'{"start":"automatic", "speed":2}\r\n')
        fault = self.root / "fault.json"
        fault.write_bytes(b'{"speed":2, "start":"automatic", "actions":["skill"]}')
        report = self.check_closed_execution(False, 0, "completed", fault=fault)
        pin = report["index_sha256"]
        for name, original in (("scene", self.scene), ("fault", fault)):
            self.assertEqual((self.out / f"{name}.json").read_bytes(), original.read_bytes())
            self.assertEqual(report[name + "_sha256"], api.sha(original))
            original.unlink()
        with patch.object(self.session, "checked", return_value=pin.encode()) as check:
            self.assertEqual(self.session.verify(pin)["state"], "completed")
            self.assertEqual(check.call_args.args[0], "scene_series")
            for change in (dict(scene_sha256=report["fault_sha256"]), dict(fault_sha256=None),
                           dict(fault_sha256=report["scene_sha256"])):
                self.session.report.write_bytes(api.encode(dict(report, **change)))
                with self.subTest(change=change), self.assertRaisesRegex(ValueError, "changed_execution"):
                    self.session.verify(pin)
            # Even replacing both the copy and its digest must not change the controller's request.
            (self.out / "fault.json").write_bytes((self.out / "scene.json").read_bytes())
            self.session.report.write_bytes(api.encode(dict(report, fault_sha256=report["scene_sha256"])))
            with self.assertRaisesRegex(ValueError, "changed_execution"):
                self.session.verify(pin)

    def test_recheck_rejects_foreign_configuration_or_missing_copy(self):
        report = self.check_closed_execution(False, 0, "completed")
        pin = report["index_sha256"]
        with patch.object(self.session, "checked", return_value=pin.encode()):
            for change in (dict(scene_sha256="a" * 64), dict(fault_sha256="b" * 64)):
                self.session.report.write_bytes(api.encode(dict(report, **change)))
                with self.subTest(change=change), self.assertRaisesRegex(ValueError, "changed_execution"):
                    self.session.verify(pin)
            self.session.report.write_bytes(api.encode(report))
            (self.out / "scene.json").unlink()
            with self.assertRaisesRegex(ValueError, "changed_execution"):
                self.session.verify(pin)

    def test_legacy_request_without_snapshots_needs_matching_digests(self):
        report = self.check_closed_execution(False, 0, "completed")
        pin = report["index_sha256"]
        (self.out / "scene.json").unlink()
        report.update(schema="arkdps.external-run/1")
        self.session.report.write_bytes(api.encode(report))
        with patch.object(self.session, "checked", return_value=pin.encode()):
            self.assertEqual(self.session.verify(pin)["state"], "completed")
            for change in (dict(scene_sha256="a" * 64), dict(fault_sha256="b" * 64)):
                self.session.report.write_bytes(api.encode(dict(report, **change)))
                with self.subTest(change=change), self.assertRaisesRegex(ValueError, "changed_execution"):
                    self.session.verify(pin)

    def test_recheck_binds_final_log_record_to_verified_batch(self):
        report = self.check_closed_execution(False, 0, "completed")
        pin = report["index_sha256"]
        log = self.out / "execution.log"
        original = log.read_bytes()
        closed = api.decode(original.splitlines()[-1])
        for last in (dict(closed, batch=str(uuid4())), dict(closed, reclaimed=0), {}, None):
            log.write_bytes(original + (json.dumps(last).encode() if last is not None else b"truncated"))
            self.session.report.write_bytes(api.encode(dict(report, log_sha256=api.sha(log))))
            with self.subTest(last=last), patch.object(self.session, "checked", return_value=pin.encode()):
                with self.assertRaisesRegex(ValueError, "changed_execution"):
                    self.session.verify(pin)

    def test_recheck_binds_each_result_to_its_slot_even_with_the_correct_final_summary(self):
        report = self.check_closed_execution(False, 0, "completed")
        pin = report["index_sha256"]
        log = self.out / "execution.log"
        begin, line, summary = log.read_bytes().splitlines(keepends=True)
        result = api.decode(line)
        with patch.object(self.session, "checked", return_value=pin.encode()):
            self.assertEqual(self.session.verify(pin)["state"], "completed")
            for field, value in dict(home="run-002", case="baseline", run=str(uuid4()), pid=22664,
                                     execution="scene_failed", final_frame=4380, outcome="defeat").items():
                foreign = dict(result, **{field: value})
                log.write_bytes(begin + json.dumps(foreign).encode() + b"\n" + summary)
                self.session.report.write_bytes(api.encode(dict(report, log_sha256=api.sha(log))))
                with self.subTest(field=field), self.assertRaisesRegex(ValueError, "changed_execution"):
                    self.session.verify(pin)

    def test_duplicate_run_key_cannot_hide_a_foreign_result_as_plain_text(self):
        report = self.check_closed_execution(False, 0, "completed")
        pin = report["index_sha256"]
        log = self.out / "execution.log"
        begin, line, summary = log.read_bytes().splitlines(keepends=True)
        ambiguous = b'{"run":"' + str(uuid4()).encode() + b'",' + line[1:]
        log.write_bytes(begin + ambiguous + line + summary)
        self.session.report.write_bytes(api.encode(dict(report, log_sha256=api.sha(log))))
        with patch.object(self.session, "checked", return_value=pin.encode()):
            with self.assertRaisesRegex(ValueError, "changed_execution"):
                self.session.verify(pin)

    def test_successful_log_requires_each_slot_once_in_index_order(self):
        report = self.check_closed_execution(False, 0, "completed", fault=self.drill_inputs())
        pin = report["index_sha256"]
        log = self.out / "execution.log"
        lines = log.read_bytes().splitlines(keepends=True)
        for label, changed in (
            ("duplicate", lines[:2] + lines[1:]),
            ("reordered", lines[2:4] + lines[:2] + lines[4:]),
            ("missing_last", lines[:-3] + lines[-1:]),
        ):
            log.write_bytes(b"".join(changed))
            self.session.report.write_bytes(api.encode(dict(report, log_sha256=api.sha(log))))
            with self.subTest(label=label), patch.object(self.session, "checked", return_value=pin.encode()):
                with self.assertRaisesRegex(ValueError, "changed_execution"):
                    self.session.verify(pin)

    def test_interrupted_log_allows_a_finished_slot_only_once_before_the_error(self):
        self.check_closed_execution(False, 0, "completed")
        self.session.report.unlink()
        index = api.read(self.session.index)
        index.update(schema="arkdps.scene-series-partial/1", first_failure="run-002")
        self.session.index.write_bytes(api.encode(index))
        pin = api.sha(self.session.index)
        log = self.out / "execution.log"
        begin, line, _ = log.read_bytes().splitlines(keepends=True)
        error = b'{"schema":"arkdps.scene-batch-error/1","error":"resource_busy","retry":false}\n'
        with patch.object(self.session, "checked", return_value=pin.encode()):
            log.write_bytes(begin + line + error)
            self.assertEqual(self.session.verify(pin)["state"], "interrupted")
            log.write_bytes(begin + line + line + error)
            with self.assertRaisesRegex(ValueError, "changed_execution"):
                self.session.verify(pin)

    def test_undispatched_interruption_rejects_another_interrupted_log_without_a_summary(self):
        report = self.check_closed_execution(True, 1, "interrupted", error="resource_busy")
        self.assertEqual(report["counts"]["dispatched"], 0)
        pin = report["index_sha256"]
        log = self.out / "execution.log"
        error = log.read_bytes()
        foreign = dict(home="run-001", case="normal", run=str(uuid4()), pid=7620,
                       execution="completed", final_frame=4377, outcome="victory")
        with patch.object(self.session, "checked", return_value=pin.encode()):
            self.assertEqual(self.session.verify(pin)["state"], "interrupted")
            log.write_bytes(b"begin run-001 normal\n" + json.dumps(foreign).encode()
                            + b"\nbegin run-002 normal\n" + error)
            self.session.report.write_bytes(api.encode(dict(report, log_sha256=api.sha(log))))
            with self.assertRaisesRegex(ValueError, "changed_execution"):
                self.session.verify(pin)
            self.session.report.unlink()
            with self.assertRaisesRegex(ValueError, "changed_execution"):
                self.session.verify(pin)

    def test_interrupted_rejects_foreign_summary_even_with_matching_log_digest(self):
        report = self.check_closed_execution(True, 1, "interrupted", error="resource_busy")
        pin = report["index_sha256"]
        log = self.out / "execution.log"
        error = log.read_bytes()
        closed = api.read(self.session.batch / "batch.json")
        closed.pop("scenes")
        foreign = dict(closed, batch=str(uuid4()), first_failure=None, failures=[],
                       all_normal_completed=True, successful=1, reclaimed=1)
        with patch.object(self.session, "checked", return_value=pin.encode()):
            self.assertEqual(self.session.verify(pin)["state"], "interrupted")
            for result, suffix in ((foreign, b""), (foreign, error), (dict(closed, reclaimed=1), b"")):
                log.write_bytes(json.dumps(result).encode() + b"\n" + suffix)
                self.session.report.write_bytes(api.encode(dict(report, log_sha256=api.sha(log))))
                with self.subTest(result=result, suffix=suffix):
                    with self.assertRaisesRegex(ValueError, "changed_execution"):
                        self.session.verify(pin)

    def test_interrupted_index_without_outcome_still_checks_available_log(self):
        report = self.check_closed_execution(True, 1, "interrupted")
        pin = report["index_sha256"]
        self.session.report.unlink()
        log = self.out / "execution.log"
        with patch.object(self.session, "checked", return_value=pin.encode()):
            self.assertEqual(self.session.verify(pin)["state"], "interrupted")
            log.write_bytes(json.dumps(dict(batch=str(uuid4()), successful=1)).encode())
            with self.assertRaisesRegex(ValueError, "changed_execution"):
                self.session.verify(pin)

    def test_interrupted_accepts_legacy_traceback_without_a_summary(self):
        report = self.check_closed_execution(True, 1, "interrupted")
        log = self.out / "execution.log"
        log.write_bytes(b"begin run-001 normal\nIntegrityError: wrong_or_unclean_root\n")
        (self.out / "scene.json").unlink()
        legacy = dict(report, schema="arkdps.external-run/1", log_sha256=api.sha(log))
        self.session.report.write_bytes(api.encode(legacy))
        pin = report["index_sha256"]
        with patch.object(self.session, "checked", return_value=pin.encode()):
            self.assertEqual(self.session.verify(pin)["state"], "interrupted")

    def test_recheck_rejects_missing_or_changed_execution_evidence(self):
        self.check_closed_execution(False, 0, "completed")
        pin = api.sha(self.session.index)
        with patch.object(self.session, "checked", return_value=pin.encode()):
            self.assertEqual(self.session.verify(pin)["state"], "completed")
            (self.out / "execution.log").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "changed_execution"):
                self.session.verify(pin)
            self.session.report.unlink()
            with self.assertRaisesRegex(ValueError, "missing_outcome"):
                self.session.verify(pin)

    def test_recheck_rejects_changed_client_or_count(self):
        report = self.check_closed_execution(False, 0, "completed")
        pin = report["index_sha256"]
        for change in (dict(client="other"), dict(requested=2), dict(requested=True)):
            self.session.report.write_text(json.dumps(dict(report, **change)), encoding="utf8")
            with self.subTest(change=change), patch.object(self.session, "checked", return_value=pin.encode()):
                with self.assertRaisesRegex(ValueError, "changed_execution"):
                    self.session.verify(pin)

    def test_resource_busy_never_falls_back_or_retries(self):
        result = self.check_closed_execution(True, 1, "interrupted", error="resource_busy")
        self.assertEqual(result["error"], "resource_busy")
        self.assertEqual(result["first_failure"], "run-001")
        self.assertFalse(self.session.slot(self.batch, 1).exists())

    def test_start_timeout_is_not_repeated(self):
        self.prepare()
        ready = dict(state="ready", run="a", pid=1, birth_filetime=2, start_by_ns=3, battle=0)
        with patch.object(self.session, "status", return_value=[ready]), patch.object(
            self.session, "checked", side_effect=subprocess.TimeoutExpired("client", 12)
        ) as call:
            with self.assertRaises(subprocess.TimeoutExpired):
                self.session.start(self.batch, 1, ready)
            self.assertEqual(call.call_count, 1)

    def test_failed_control_reason_propagates_once(self):
        for item in ("expired_start", "duplicate_start", "wrong_dispatch"):
            data = json.dumps(dict(error=item, retry=False)).encode()
            exc = subprocess.CalledProcessError(1, "command", output=data)
            with self.subTest(item=item), patch.object(api.subprocess, "run", side_effect=exc) as cmd:
                with self.assertRaisesRegex(ValueError, item):
                    self.session.checked("scene_follow", "start")
                cmd.assert_called_once()
        for data in (b"", b"unparseable", b"[]", b'{"error":"unconfirmed"}'):
            exc = subprocess.CalledProcessError(1, "command", output=data)
            with self.subTest(data=data), patch.object(api.subprocess, "run", side_effect=exc):
                with self.assertRaises(subprocess.CalledProcessError):
                    self.session.checked("scene_follow", "start")

    def test_interrupted_export_cannot_pass(self):
        self.prepare()
        api.write(self.session.index, dict(batch=self.batch, schema="arkdps.scene-series-partial/1", counts={},
                                          first_failure="run-001", product_validation="not_run"))
        pin = api.sha(self.session.index)
        with patch.object(self.session, "checked", return_value=pin.encode()) as call:
            self.assertEqual(self.session.verify(pin)["state"], "interrupted")
            with self.assertRaisesRegex(ValueError, "changed_index"):
                self.session.verify(sha256(b"wrong").hexdigest())
            self.assertEqual(call.call_count, 1)

    def test_follow_propagates_terminal_error(self):
        self.prepare()
        with patch.object(api.subprocess, "Popen") as popen:
            watcher = popen.return_value.__enter__.return_value
            watcher.stdout = BytesIO(b'{"state":"failed"}\n{"error":"unconfirmed_cleanup"}\n')
            reader = self.session.follow(self.batch, 1)
            self.assertEqual(next(reader)["state"], "failed")
            with self.assertRaisesRegex(ValueError, "unconfirmed_cleanup"):
                next(reader)
            self.assertEqual(popen.call_count, 1)

    def test_resume_after_ready_includes_both_timeout_and_cleanup(self):
        self.prepare()
        records = [
            dict(seq=2, state="failed", battle=0, error="external_not_ready", retry=False),
            dict(seq=3, state="reclaimed", battle=0, service_clean=True),
        ]
        with patch.object(api.subprocess, "Popen") as popen:
            watcher = popen.return_value.__enter__.return_value
            watcher.stdout = BytesIO(b"".join(json.dumps(e).encode() + b"\n" for e in records))
            watcher.wait.return_value = watcher.poll.return_value = 0
            self.assertEqual(list(self.session.follow(self.batch, 1, after=1, timeout=22)), records)
            command = popen.call_args.args[0]
            self.assertEqual(command[command.index("--after") + 1], "1")
            self.assertEqual(command[command.index("--timeout") + 1], "22")
            self.assertEqual(command[command.index("--batch") + 1], self.batch)
            self.assertNotIn("start", command)
            watcher.terminate.assert_not_called()

    def test_closing_reader_only_releases_its_subscription(self):
        self.prepare()
        with patch.object(api.subprocess, "Popen") as popen, patch.object(api.subprocess, "run") as run:
            watcher = popen.return_value.__enter__.return_value
            watcher.stdout = BytesIO(b'{"state":"running"}\n')
            watcher.poll.return_value = None
            reader = self.session.follow(self.batch, 1)
            self.assertEqual(next(reader)["state"], "running")
            reader.close()
            watcher.terminate.assert_called_once_with()
            watcher.wait.assert_called_once_with(timeout=10)
            popen.assert_called_once()
            self.assertIn("integration.scene_follow", popen.call_args.args[0])
            run.assert_not_called()
            self.assertFalse(self.session.report.exists())

    def test_disallow_grant_after_timeout_even_if_ready_file_remains(self):
        self.prepare()
        ready = dict(state="ready", run="trial", pid=3, birth_filetime=10, battle=0, start_by_ns=111)
        failed = dict(state="failed", battle=0, error="external_not_ready", retry=False)
        with patch.object(self.session, "status", return_value=[ready, failed]), \
                patch.object(self.session, "checked") as checked:
            with self.assertRaisesRegex(ValueError, "not_awaiting_start"):
                self.session.start(self.batch, 1, ready, without_recorder=True)
            checked.assert_not_called()
