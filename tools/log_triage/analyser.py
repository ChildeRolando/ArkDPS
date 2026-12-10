"""Background analyser: the model as a pipeline stage, off the capture path.

The ordering here is the whole design. Rules copy evidence into ``kept`` the
moment a record lands, so nothing depends on a model being reachable. This
worker then reads those kept seeds and attaches a verdict, asynchronously, in
its own thread.

Two constraints forced that split once measured:

* A model call takes 5–10 s in the good case. The capture burst is up to
  215 MB/min with dozens of episodes, so a synchronous call would stall ingest.
* Arms fail for reasons outside our control — exhausted quota, a switchboard
  needing its own credentials, a timeout. If the arm sat on the write path, a
  quota error would become a data-loss event.

So a failure here costs a label, never a record.
"""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import arm as _arm


class Analyser:
    """Pulls unjudged seeds and asks an arm to tag them."""

    def __init__(self, database, arm, *, interval=5.0, batch=4, only_severity=None,
                 on_error=None):
        self.db = database
        self.arm = arm
        self.interval = interval
        self.batch = batch
        # A rule id list narrows what reaches the model. Empty means every seed,
        # which is only sensible when episodes are rare.
        self.only_severity = list(only_severity or [])
        self.on_error = on_error
        self.thread = None
        self.stopped = threading.Event()
        self.counts = {'judged': 0, 'failed': 0, 'skipped': 0}
        # What the panel shows as "analysing now". A seed id, or None when idle.
        self.current_seed = None
        self.started_at = None

    # ------------------------------------------------------------- lifecycle

    def start(self):
        if self.arm is None or not self.arm.available:
            reason = getattr(self.arm, 'resolve_error', None) or '未启用'
            self._report('分析器未启动：%s；证据仍按规则留存，仅不带标签' % reason)
            return False
        self.thread = threading.Thread(target=self._run, name='triage-analyser',
                                       daemon=True)
        self.thread.start()
        return True

    def stop(self, timeout=5.0):
        self.stopped.set()
        if self.arm is not None:
            # A real investigation may be minutes into a call; do not leave the
            # agent subprocess running after the watcher exits.
            self.arm.cancel()
        if self.thread is not None:
            self.thread.join(timeout)

    def _run(self):
        while not self.stopped.is_set():
            try:
                worked = self.run_once()
            except Exception as exc:  # a broken arm must never kill the watcher
                self._report('分析器异常：%s: %s' % (type(exc).__name__, exc))
                worked = 0
            if not worked:
                self.stopped.wait(self.interval)

    # ---------------------------------------------------------------- one pass

    def run_once(self):
        seeds = self.db.unanalysed_seeds(limit=self.batch,
                                         severity=self.only_severity or None)
        if not seeds:
            return 0
        worked = 0
        for seed in seeds:
            if self.stopped.is_set():
                break
            summary = self.db.seed_summary(seed['id'])
            if summary is None:
                self.db.mark_analysis_failed(seed['id'], '摘要缺失')
                self.db.bump('analysis_failed')
                self.counts['failed'] += 1
                worked += 1
                continue
            if self.arm is None:
                # 'off' arm: record the intent so the queue advances, but make
                # clear no judgement happened.
                self.db.mark_analysis_failed(seed['id'], '未配置分析手臂')
                self.counts['skipped'] += 1
                worked += 1
                continue
            self.current_seed = seed['id']
            self.started_at = time.monotonic()
            try:
                decision = self.arm.decide(summary, seed=seed)
            finally:
                self.current_seed = None
                self.started_at = None
            if decision is None:
                self.db.mark_analysis_failed(seed['id'], '模型未给出可用判定')
                self.db.bump('analysis_failed')
                self.counts['failed'] += 1
            else:
                self.db.annotate(seed['id'], decision)
                self.db.bump('analysed')
                self.counts['judged'] += 1
            worked += 1
        return worked

    def busy(self):
        """(seed_id, seconds elapsed) while a call is in flight, else None."""
        seed = self.current_seed
        if seed is None or self.started_at is None:
            return None
        return seed, time.monotonic() - self.started_at

    def _report(self, message):
        if self.on_error is not None:
            try:
                self.on_error(message)
                return
            except Exception:
                pass
        print('analyser: %s' % message, flush=True)


def analyser_from_config(config, database, on_error=None):
    """Build an analyser; returns an inert one when the arm is switched off."""
    section = config.get('analysis') or {}
    if not isinstance(section, dict):
        raise ValueError('配置项 analysis 必须是对象')
    # Older investigation configs granted shell access. Require explicit consent
    # to this provider and the bounded summary format before sending any data.
    enabled = section.get('enabled') is True and section.get('mode') == 'summary_only'
    name = section.get('arm', 'claude') if enabled else 'off'
    arm = _arm.Arm(name=name, model=section.get('model', 'opus'),
                   timeout=float(section.get('timeout_seconds', _arm.DEFAULT_TIMEOUT)),
                   on_error=on_error)
    return Analyser(database, arm,
                    interval=float(section.get('interval_seconds', 5.0)),
                    batch=int(section.get('batch', 4)),
                    only_severity=section.get('only_rules'),
                    on_error=on_error)
