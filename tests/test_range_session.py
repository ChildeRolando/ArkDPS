"""Exercise the external session contract with no game, privilege request or collector."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import subprocess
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

    def prepare(self):
        self.session.batch.mkdir(parents=True)
        api.write(self.session.batch / "batch-input.json",
                  dict(batch=self.batch, cases=["normal"], client="2.8.01", count=1,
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

    def check_closed_execution(self, partial, exit_code, expected):
        def fake_controller(args, **options):
            self.assertIn("integration.scene_batch", args)
            self.assertFalse(options["check"])
            self.session.batch.mkdir()
            api.write(self.session.batch / "batch-input.json",
                      dict(batch=self.batch, cases=["normal"], client="2.8.01", count=1,
                           scene=api.read(self.scene), fault=None))
            api.write(self.session.batch / "batch.json", dict(batch=self.batch))
            return Mock(returncode=exit_code)

        def fake_reader(module, *args):
            if "--export" in args:
                api.write(self.session.index, dict(
                    batch=self.batch, schema="arkdps.scene-series-" + ("partial/1" if partial else "index/1"),
                    counts={"normal_completed": int(not partial)}, first_failure="run-001" if partial else None,
                    product_validation="not_run",
                ))
            return api.sha(self.session.index).encode()

        with patch.object(api.subprocess, "run", side_effect=fake_controller) as call, patch.object(
            self.session, "checked", side_effect=fake_reader
        ) as checked:
            answer = self.session.execute(self.scene, "2.8.01")
            self.assertEqual(call.call_count, 1)
            self.assertEqual(checked.call_count, 2 if partial else 3)
            self.assertEqual(api.read(self.session.report), answer)
            self.assertEqual(answer["state"], expected)
            self.assertEqual(answer["batch"], self.batch)
            self.assertEqual(answer["exit_code"], exit_code)
            self.assertEqual(answer["index_sha256"], api.sha(self.session.index))
            self.assertFalse(answer["retry"])

    def test_completed_export(self):
        self.check_closed_execution(False, 0, "completed")

    def test_closed_partial_export(self):
        self.check_closed_execution(True, 1, "interrupted")

    def test_complete_index_cannot_mask_controller_failure(self):
        self.check_closed_execution(False, 1, "controller_failed")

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
