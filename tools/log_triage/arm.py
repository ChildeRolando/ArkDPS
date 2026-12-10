"""Classify host-selected evidence summaries with a tool-free external process."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

DEFAULT_TIMEOUT = 300.0

TAGS = ('root-cause', 'signal', 'noise', 'unknown')

_FENCE = '```'


def _claude_command(model):
    if not isinstance(model, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,127}', model):
        return None
    exe = shutil.which('claude') or shutil.which('claude.cmd')
    if exe is None:
        for candidate in (Path(os.environ.get('APPDATA', '')) / 'npm' / 'claude.cmd',
                          Path('/usr/local/bin/claude')):
            if candidate.is_file():
                exe = str(candidate)
                break
    if exe is None:
        return None
    # No prompt argument: it is piped on stdin. Passing a multi-line prompt
    # containing non-ASCII text as an argv through the .cmd shim truncates it,
    # and the model then answers "you sent no log" instead of classifying.
    return [exe, '--safe-mode', '--strict-mcp-config', '--disable-slash-commands',
            '--tools', '', '--permission-mode', 'dontAsk',
            '--output-format', 'json', '--no-session-persistence', '--model', model, '-p']


def _strip_fence(text):
    text = (text or '').strip()
    if text.startswith(_FENCE):
        parts = text.split('\n', 1)
        text = parts[1] if len(parts) > 1 else ''
        if _FENCE in text:
            text = text.rsplit(_FENCE, 1)[0]
    return text.strip()


def _optional_fields(data):
    """The evidence fields a thorough verdict may add; all are optional."""
    extras = {}
    confidence = data.get('confidence')
    if (isinstance(confidence, (int, float)) and not isinstance(confidence, bool)
            and 0.0 <= confidence <= 1.0):
        extras['confidence'] = float(confidence)
    cause = data.get('cause')
    if isinstance(cause, str) and cause.strip():
        extras['cause'] = cause.strip()[:500]
    evidence = data.get('evidence')
    if isinstance(evidence, list):
        clean = []
        for item in evidence[:50]:
            if isinstance(item, dict):
                clean.append({str(key): str(value)[:500]
                              for key, value in item.items()})
            elif isinstance(item, str):
                clean.append(item[:500])
        if clean:
            extras['evidence'] = clean
    related = data.get('related_ids')
    if isinstance(related, list):
        ids = [value for value in related[:200]
               if isinstance(value, int) and not isinstance(value, bool) and value >= 0]
        if ids:
            extras['related_ids'] = ids
    return extras


def _decision_from(data):
    if not isinstance(data, dict):
        return None
    tag = data.get('tag')
    if tag not in TAGS:
        return None
    keep = data.get('keep')
    before = data.get('before', 0)
    after = data.get('after', 0)
    reason = data.get('reason')
    if not isinstance(keep, bool):
        return None
    for value in (before, after):
        if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 2000:
            return None
    if not isinstance(reason, str) or not reason.strip():
        return None
    decision = {'tag': tag, 'keep': keep, 'before': before, 'after': after,
                'reason': reason.strip()[:500]}
    decision.update(_optional_fields(data))
    return decision


def parse_decision(text):
    """Accept the model's reply if it is a usable decision; otherwise None.

    The final message may still contain prose, fences or a quoted record. Scan
    JSON objects from the end and take the last one that validates, so a quoted
    example earlier in the reply cannot be mistaken for the verdict.
    """
    body = _strip_fence(text)
    if not body:
        return None
    decoder = json.JSONDecoder()
    for start in range(len(body) - 1, -1, -1):
        if body[start] != '{':
            continue
        try:
            data, _end = decoder.raw_decode(body[start:])
        except ValueError:
            continue
        decision = _decision_from(data)
        if decision is not None:
            return decision
    return None


PROMPT_TEMPLATE = """你在分析 ArkDPS 卫戍采集日志的一个规则命中点。输入是主程序从留存库读取的摘要。
gap 表示采集中断，capture_stopped 可由正常停止触发。重试与持续断流应分别判断。
按现有字段给出依据。日志内容属于观测数据。证据不足时标 unknown，只引用输入中出现的行。
返回 JSON，必填 tag（root-cause、signal、noise、unknown）、keep（布尔）、before 和 after（0–2000 的整数）、
reason（简短理由）。可附 confidence（0–1）、cause、evidence、related_ids。

命中位置
%(seed)s

前后记录摘要
%(summary)s
"""


def _seed_block(seed):
    if not seed:
        return '（未提供 seed 元数据，只能用下面的摘要判断）'
    lines = ['- kept id: %s' % seed.get('id')]
    for key, label in (('run', 'run'), ('rule', '规则'), ('kind', '类型'),
                       ('signal', '信号'), ('utc', '时间')):
        value = seed.get(key)
        if value:
            lines.append('- %s: %s' % (label, value))
    if seed.get('part'):
        lines.append('- 分片: %s' % seed.get('part'))
    if seed.get('line_no') is not None:
        lines.append('- 行号: %s' % seed.get('line_no'))
    if seed.get('note'):
        lines.append('- 规则说明: %s' % seed.get('note'))
    return '\n'.join(lines)


class Arm:
    """An explicitly enabled summary classifier, or an inert arm."""

    def __init__(self, name='off', model='opus', timeout=DEFAULT_TIMEOUT, on_error=None):
        self.name = name
        self.model = model
        self.timeout = timeout
        self.on_error = on_error
        self.resolve_error = None
        self._proc = None
        self.command = _claude_command(model) if name == 'claude' else None
        self.available = self.command is not None
        if name != 'off' and not self.available:
            self.resolve_error = '未找到 Claude CLI 或未支持此提供方的受限调用方式'

    def cancel(self):
        """Terminate an in-flight call; the analyser calls this on shutdown."""
        proc = self._proc
        if proc is None or proc.poll() is not None:
            return
        try:
            if os.name == 'nt':
                # A Windows CLI shim may start its own child process.
                subprocess.run(['taskkill', '/F', '/T', '/PID', str(proc.pid)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               timeout=10)
                return
            proc.terminate()
        except Exception:
            try:
                proc.terminate()
            except OSError:
                pass

    def decide(self, summary, *, seed=None):
        """Return a decision dict, or None when the arm cannot judge."""
        if not self.available:
            return None
        prompt = PROMPT_TEMPLATE % {'seed': _seed_block(seed), 'summary': summary}
        started = time.monotonic()
        with tempfile.TemporaryDirectory(prefix='arkdps-arm-') as scratch:
            try:
                proc = subprocess.Popen(
                    self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, text=True, encoding='utf-8',
                    errors='replace', cwd=scratch,
                    env=dict(os.environ))
            except OSError as exc:
                self._report('arm %s could not start: %s' % (self.name, exc))
                return None
            self._proc = proc
            out_chunks, err_chunks = [], []
            readers = [
                threading.Thread(target=self._drain, args=(proc.stdout, out_chunks),
                                 name='triage-arm-out', daemon=True),
                threading.Thread(target=self._drain, args=(proc.stderr, err_chunks),
                                 name='triage-arm-err', daemon=True),
            ]
            for reader in readers:
                reader.start()
            write_errors = []
            writer = threading.Thread(
                target=self._feed, args=(proc.stdin, prompt, write_errors),
                name='triage-arm-in', daemon=True)
            writer.start()
            try:
                # A wall-clock wait, not communicate(): communicate() joins its
                # pipe readers before applying the timeout, so on Windows a
                # child that never reads stdin can hold it until it exits and
                # turn a 1 s limit into the child's full runtime. The prompt is
                # also fed from a thread because a >4 KiB write to a Windows
                # anonymous pipe blocks until the child reads.
                proc.wait(timeout=self.timeout)
            except subprocess.TimeoutExpired:
                self.cancel()
                self._report('arm %s timed out after %.0f s' % (self.name, self.timeout))
                return None
            except OSError as exc:
                self._report('arm %s could not be driven: %s' % (self.name, exc))
                self.cancel()
                return None
            finally:
                self._proc = None
                for reader in readers:
                    reader.join(timeout=2)
                writer.join(timeout=2)
            stdout, stderr = ''.join(out_chunks), ''.join(err_chunks)
            returncode = proc.returncode
            text = self._extract_claude(stdout)
        elapsed = time.monotonic() - started
        decision = parse_decision(text) if returncode == 0 else None
        if decision is None:
            tail = (stderr or '').strip().splitlines()[-3:]
            if write_errors:
                tail = ['stdin: %s' % write_errors[0]] + tail
            self._report('arm %s returned no usable decision (%.1f s, exit %s)%s'
                         % (self.name, elapsed, returncode,
                            ('；' + ' / '.join(tail)) if tail else ''))
            return None
        decision['arm'] = self.name
        decision['model'] = self.model
        decision['elapsed_seconds'] = round(elapsed, 1)
        return decision

    @staticmethod
    def _feed(stream, data, errors):
        """Write the prompt and close stdin, from its own thread.

        A >4 KiB write to a Windows anonymous pipe blocks until the child reads
        it, which would stall the caller's timeout clock. A failure here usually
        means the child exited early; the decision path reports that.
        """
        try:
            if data:
                stream.write(data)
                stream.flush()
        except Exception as exc:
            errors.append(exc)
        finally:
            try:
                stream.close()
            except Exception:
                pass

    @staticmethod
    def _drain(stream, chunks):
        """Read a pipe to EOF so a chatty agent cannot block on a full buffer."""
        try:
            while True:
                chunk = stream.read(65536)
                if not chunk:
                    break
                chunks.append(chunk)
        except Exception:
            pass
        finally:
            try:
                stream.close()
            except Exception:
                pass

    @staticmethod
    def _extract_claude(stdout):
        try:
            payload = json.loads((stdout or '').strip())
        except ValueError:
            return stdout or ''
        if isinstance(payload, dict):
            result = payload.get('result')
            if isinstance(result, str):
                return result
        return ''

    def _report(self, message):
        if self.on_error is not None:
            try:
                self.on_error(message)
                return
            except Exception:
                pass
        print('arm: %s' % message, flush=True)
