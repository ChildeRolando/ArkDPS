"""External client for an installed local range, using only its public commands.

Use a trusted, explicitly selected controller directory and an already authorized
offline test window. This client never requests elevation, selects a collector,
changes product configuration, restarts a failed job or supplies a product verdict.
"""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from uuid import UUID, uuid4


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def unique(items):
    data = dict(items)
    require(len(data) == len(items), "duplicate_key")
    return data


def decode(data):
    return json.loads(data, object_pairs_hook=unique)


def read(path):
    require(path.resolve(strict=True) == path and path.is_file(), "unexpected_file")
    return decode(path.read_bytes())


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def read_pinned(path, digest, reason):
    require(path.is_file() and path.resolve() == path, reason)
    raw = path.read_bytes()
    require(sha256(raw).hexdigest() == digest, reason)
    try:
        return decode(raw)
    except ValueError as exc:
        raise ValueError(reason) from exc


def error_code(code):
    if type(code) is str and code.isascii() and code.isidentifier() and len(code) <= 100:
        return code
    return None


def log_record(line):
    try:
        record = decode(line)
    except (json.JSONDecodeError, UnicodeDecodeError):
        # Progress messages and legacy tracebacks are plain text.
        return None
    except ValueError as exc:
        # An ambiguous object (e.g. two run IDs) must not disappear from verification.
        raise ValueError("changed_execution") from exc
    return record if type(record) is dict else None


def controller_error(log):
    """Accept only the controller's final structured reason, never arbitrary log text."""
    with log.open("rb") as stream:
        stream.seek(max(0, log.stat().st_size - 2048))
        lines = stream.read().splitlines()
    try:
        last = log_record(lines[-1]) if lines else None
    except ValueError:
        return None
    if not last or last.get("schema") != "arkdps.scene-batch-error/1" or last.get("retry") is not False:
        return None
    return error_code(last.get("error"))


def encode(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n").encode("utf8")


def check_batch_log(log, closed, attempts, *, require_summary):
    """Check every reported result, even when a traceback replaces the final summary."""
    expected = encode({k: v for k, v in closed.items() if k != "scenes"})
    # scene_batch prints each finished slot once, in order, without a batch ID.
    results = (
        encode(dict(home=row["slot"], case=row["case"], run=row["run"], pid=row["pid"],
                    execution=row["execution"], final_frame=row["frame"], outcome=row["outcome"]))
        for row in attempts
    )
    ends_in_summary = False
    with log.open("rb") as stream:
        for line in stream:
            record = log_record(line)
            ends_in_summary = record is not None and "batch" in record
            if ends_in_summary:
                require(encode(record) == expected, "changed_execution")
            elif record is not None and ("home" in record or "run" in record):
                require(encode(record) == next(results, None), "changed_execution")
    if require_summary:
        require(ends_in_summary and next(results, None) is None, "changed_execution")


def write(path, value):
    publish(path, encode(value))


def publish(path, raw):
    """Publish only complete files, leaving an existing receipt untouched."""
    pending = path.with_name("." + uuid4().hex + ".partial")
    stream = pending.open("xb")
    try:
        with stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(pending, path)
    finally:
        pending.unlink(missing_ok=True)


def snapshot(source, target):
    raw = source.read_bytes()
    publish(target, raw)
    return sha256(raw).hexdigest()


def legacy_inputs(request, pin):
    """Version 1 kept only the parsed request. Noncanonical bytes need independent evidence."""
    archive = Path(__file__).resolve().with_name("evidence") / "ark48-external-session-20261217.json"
    if archive.is_file():
        for record in read(archive).values():
            if isinstance(record, dict) and record.get("index_sha256") == pin:
                return record["scene_sha256"], record["fault_sha256"]
    return tuple(sha256(encode(value)).hexdigest() if value is not None else None
                 for value in (request["scene"], request["fault"]))


class Session:
    """One fresh batch, with one directory and one independent result per slot."""

    def __init__(self, controller, output):
        self.root = Path(controller).resolve(strict=True)
        self.output = Path(output).resolve()
        self.batch = self.output / "batch"
        self.index = self.output / "index.json"
        self.report = self.output / "outcome.json"
        for name in ("scene_batch", "series_index", "scene_follow", "scene_series"):
            require((self.root / "integration" / f"{name}.py").is_file(), "range_not_installed")

    def command(self, module, *args):
        return [sys.executable, "-B", "-X", "utf8", "-m", "integration." + module, *map(str, args)]

    def checked(self, module, *args, timeout=120):
        try:
            return subprocess.run(
                self.command(module, *args), cwd=self.root, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, check=True, timeout=timeout,
            ).stdout
        except subprocess.CalledProcessError as exc:
            if module != "scene_follow" or not exc.stdout:
                raise
            try:
                error = decode(exc.stdout)
            except ValueError:
                raise exc from None
            if (type(error) is dict and error.get("retry") is False
                    and type(error.get("error")) is str and error["error"]):
                raise ValueError(error["error"]) from exc
            raise

    def execute(self, scene, client, count=1, *, fault=None):
        """Block until the controller closes. Other processes can watch and grant start."""
        require(type(count) is int and 1 <= count <= 30, "invalid_count")
        require(isinstance(client, str) and client and not client.startswith("-"), "client_required")
        scene = Path(scene).resolve(strict=True)
        fault = Path(fault).resolve(strict=True) if fault is not None else None
        self.output.mkdir()
        scene_copy = self.output / "scene.json"
        fault_copy = self.output / "fault.json"
        args = ["run", self.batch, scene_copy, "--count", count, "--client", client]
        if fault is not None:
            args += ["--fault", fault_copy]
        log = self.output / "execution.log"
        result = dict(schema="arkdps.external-run/2", client=client, requested=count, retry=False,
                      scene_sha256=snapshot(scene, scene_copy),
                      fault_sha256=snapshot(fault, fault_copy) if fault else None,
                      state="launch_failed", product_validation="not_run")
        try:
            # The controller owns lifetime limits and the only client lock. Never terminate
            # an active controller because a subscriber has reached its wait deadline.
            with log.open("xb") as stream:
                finished = subprocess.run(
                    self.command("scene_batch", *args), cwd=self.root,
                    stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT, check=False,
                )
            result.update(exit_code=finished.returncode, log_sha256=sha(log), state="no_closed_batch")
            if finished.returncode:
                reason = controller_error(log)
                if reason:
                    result.update(error=reason)
            if (self.batch / "batch.json").is_file():
                result["state"] = "export_failed"
                request = read(self.batch / "batch-input.json")
                require(result["scene_sha256"] == sha(scene)
                        and result["fault_sha256"] == (sha(fault) if fault else None),
                        "changed_request")
                self._check_request(request, result, "changed_request")
                export = self.checked("series_index", self.batch, "--export", self.index)
                pin = export.decode("utf8").split()[0]
                result["index_sha256"] = pin
                summary = self._verify_index(pin, finished.returncode)
                require(summary["batch"] == request["batch"], "wrong_export")
                result.update(summary)
        finally:
            write(self.report, result)
        return result

    def _check_request(self, request, report, reason):
        require(request["client"] == report.get("client") and type(report.get("requested")) is int
                and report["requested"] == request["count"]
                and "scene_sha256" in report and "fault_sha256" in report
                and (report["fault_sha256"] is None) == (request["fault"] is None), reason)
        if report.get("schema") == "arkdps.external-run/1":
            require((report["scene_sha256"], report["fault_sha256"])
                    == legacy_inputs(request, report["index_sha256"]), reason)
            return
        require(report.get("schema") == "arkdps.external-run/2", reason)
        for name in ("scene", "fault"):
            path = self.output / (name + ".json")
            if name == "fault" and request[name] is None:
                require(not path.exists(), reason)
                continue
            value = read_pinned(path, report[name + "_sha256"], reason)
            require(encode(value) == encode(request[name]), reason)

    def verify(self, expected_sha256):
        """Compare an existing index with both a saved digest and local originals."""
        # The controller can exit unsuccessfully after closing a complete index.
        # An index alone can prove interruption, never successful execution.
        if not self.report.exists():
            return self._verify_index(expected_sha256, None)
        report = read(self.report)
        code = report.get("exit_code")
        require(type(code) is int, "changed_execution")
        summary = self._verify_index(expected_sha256, code)
        request = read(self.batch / "batch-input.json")
        log = self.output / "execution.log"
        require(report.get("retry") is False and request["batch"] == summary["batch"]
                and all(k in report and report[k] == v for k, v in summary.items())
                and log.is_file() and report.get("log_sha256") == sha(log), "changed_execution")
        self._check_request(request, report, "changed_execution")
        return dict(summary, exit_code=code)

    def _verify_index(self, expected_sha256, exit_code):
        require(sha(self.index) == expected_sha256, "changed_index")
        raw = self.checked("series_index", self.batch, "--verify", self.index)
        require(raw.decode("utf8").split()[0] == expected_sha256, "different_export")
        data = read(self.index)
        require(data["schema"] in ("arkdps.scene-series-index/1", "arkdps.scene-series-partial/1"),
                "different_export")
        partial = data["schema"] == "arkdps.scene-series-partial/1"
        require(partial or exit_code is not None, "missing_outcome")
        log = self.output / "execution.log"
        # A partial index can stand alone, but any available log must belong to this batch.
        if exit_code is not None or log.is_file():
            closed = read_pinned(self.batch / "batch.json", data["report_sha256"], "changed_execution")
            require(log.is_file() and closed["batch"] == data["batch"], "changed_execution")
            check_batch_log(log, closed, data["attempts"], require_summary=not partial and exit_code == 0)
            if not partial:
                # series_index rebuilt both flags. drills_verified is also false without --fault.
                failed = closed["all_normal_completed"] is False or (
                    data["fault"] is not None and closed["drills_verified"] is False
                )
                if exit_code == 0 or not failed:
                    self.checked("scene_series", self.index, "--sha256", expected_sha256)
        require(sha(self.index) == expected_sha256 and data["product_validation"] == "not_run",
                "different_export")
        state = "controller_failed" if exit_code else "completed"
        return dict(batch=data["batch"], counts=data["counts"], first_failure=data["first_failure"],
                    state="interrupted" if partial else state,
                    index_sha256=expected_sha256, product_validation="not_run")

    def wait_batch(self, timeout=60):
        require(0 < timeout <= 1800, "invalid_wait")
        expiry = time.monotonic() + timeout
        request = self.batch / "batch-input.json"
        while not request.is_file():
            require(not self.report.exists(), "batch_unavailable")
            require(time.monotonic() < expiry, "batch_wait_timeout")
            time.sleep(0.2)
        identity = read(request)["batch"]
        require(isinstance(identity, str) and str(UUID(identity)) == identity, "invalid_batch")
        return identity

    def slot(self, batch, number):
        request = read(self.batch / "batch-input.json")
        require(request["batch"] == batch and type(number) is int
                and 1 <= number <= len(request["cases"]), "unknown_slot")
        return self.batch / f"run-{number:03}"

    def follow(self, batch, number, *, after=0, timeout=600):
        """Yield the original file events, including failed followed by reclaimed."""
        slot = self.slot(batch, number)
        cmd = self.command("scene_follow", "follow", slot, "--batch", batch,
                           "--after", after, "--timeout", timeout)
        with subprocess.Popen(cmd, cwd=self.root, stdout=subprocess.PIPE, stdin=subprocess.DEVNULL) as watcher:
            try:
                for line in watcher.stdout:
                    event = decode(line)
                    require("state" in event, event.get("error", "invalid_event"))
                    yield event
                require(watcher.wait(timeout=10) == 0, "subscription_failed")
            finally:
                # Only this private read-only subscription process. The batch keeps running.
                if watcher.poll() is None:
                    watcher.terminate()
                    watcher.wait(timeout=10)

    def status(self, batch, number):
        slot = self.slot(batch, number)
        return decode(self.checked("scene_follow", "status", slot, "--batch", batch))["events"]

    def lookup(self, batch, run, battle):
        """Return one run's full timeline, including the zero-ID prefix before start."""
        request = read(self.batch / "batch-input.json")
        require(request["batch"] == batch, "wrong_dispatch")
        require(type(run) is str and run, "wrong_run")
        require(type(battle) is int and battle >= 0, "wrong_battle")
        matches = []
        for number in range(1, len(request["cases"]) + 1):
            path = self.batch / f"run-{number:03}" / "dispatched.json"
            if path.is_file():
                dispatch = read(path)
                require(dispatch["batch"] == batch, "wrong_dispatch")
                if dispatch["run"] == run:
                    matches.append(number)
        require(len(matches) == 1, "wrong_run")
        events = self.status(batch, matches[0])
        current = 0
        for event in events:
            require(event["run"] == run, "wrong_run")
            if event["state"] == "started":
                require(current == 0 and battle > 0, "wrong_battle")
                current = battle
            require(type(event["battle"]) is int and event["battle"] == current, "wrong_battle")
        require(current == battle, "wrong_battle")
        return events

    def start(self, batch, number, ready, *, without_recorder=False):
        """Send a single request for a specific external readiness event, never retry."""
        slot = self.slot(batch, number)
        require(type(without_recorder) is bool, "invalid_recorder_mode")
        require(ready["state"] == "ready" and "start_by_ns" in ready
                and all(type(ready[k]) is int for k in ("pid", "birth_filetime", "battle", "start_by_ns"))
                and ready["battle"] == 0 and self.status(batch, number) == [ready], "not_awaiting_start")
        result = self.checked("scene_follow", "start", slot, "--run", ready["run"],
                              "--pid", ready["pid"], "--birth", ready["birth_filetime"],
                              *(["--without-recorder"] if without_recorder else []), timeout=12)
        answer = decode(result)
        signal = slot / "lifecycle/start.json"
        expected = dict(run=ready["run"], pid=ready["pid"], action="start")
        if without_recorder:
            expected.update(without_recorder=True, birth_filetime=ready["birth_filetime"])
        require(answer["run"] == ready["run"] and read(signal) == expected
                and answer["request_sha256"] == sha(signal), "wrong_start_receipt")
        return answer


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--controller", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run")
    run.add_argument("--scene", type=Path, required=True)
    run.add_argument("--client", required=True)
    run.add_argument("--count", type=int, required=True)
    run.add_argument("--fault", type=Path)
    verify = commands.add_parser("verify")
    verify.add_argument("--sha256", required=True)
    status = commands.add_parser("status")
    status.add_argument("--batch", required=True)
    status.add_argument("--run", required=True)
    status.add_argument("--battle", type=int, required=True)
    args = parser.parse_args()
    session = Session(args.controller, args.output)
    if args.command == "status":
        events = session.lookup(args.batch, args.run, args.battle)
        print(json.dumps(dict(events=events), ensure_ascii=False))
        return
    if args.command == "verify":
        answer = session.verify(args.sha256)
    else:
        answer = session.execute(args.scene, args.client, args.count, fault=args.fault)
    print(json.dumps(answer, ensure_ascii=False))
    raise SystemExit(0 if answer["state"] == "completed" else 1)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, IndexError, TypeError, subprocess.SubprocessError) as exc:
        reason = error_code(str(exc)) if isinstance(exc, ValueError) else None
        print(json.dumps(dict(error=reason or type(exc).__name__, retry=False)))
        raise SystemExit(1)
