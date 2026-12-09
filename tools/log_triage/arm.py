"""Model arms: the analyser that tags an episode and suggests its span.

An arm is an external command that takes a prompt on argv and returns JSON. It
is deliberately a subprocess, not an HTTP client:

* the MCP SDK is absent everywhere here, and the endpoints this machine exposes
  are a switchboard needing its own credentials;
* a subprocess is easy to kill, easy to time out, and cannot wedge the caller;
* swapping arms is a config change, not a code change.

Anything an arm does can fail — quota, timeout, an unparseable reply — so every
call returns a decision or ``None``. ``None`` means "not judged"; the caller
keeps the rule-based evidence untouched. No failure mode may drop a record.

Arms are invoked with an empty working directory and with tools disallowed: an
unscripted agent will otherwise wander off to read files in the current folder
and take two minutes instead of five seconds doing it.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

DEFAULT_TIMEOUT = 120.0

TAGS = ('root-cause', 'signal', 'noise', 'unknown')

_FENCE = '```'


def _claude_command(model):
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
    return [exe, '--output-format', 'json', '--no-session-persistence',
            '--disallowedTools', 'Bash Read Edit Write Grep Glob WebFetch WebSearch Task',
            '--model', model, '-p']


def _codex_command(model):
    exe = shutil.which('codex') or shutil.which('codex.cmd')
    if exe is None:
        for candidate in (Path(os.environ.get('APPDATA', '')) / 'npm' / 'codex.cmd',
                          Path('/usr/local/bin/codex')):
            if candidate.is_file():
                exe = str(candidate)
                break
    if exe is None:
        return None
    # --output-last-message writes the final reply to a file, which avoids
    # parsing the progress narration codex prints to stderr. Prompt arrives on
    # stdin for the same reason as the Claude arm.
    return [exe, 'exec', '--sandbox', 'read-only', '--ephemeral',
            '--skip-git-repo-check', '--color', 'never']


def _strip_fence(text):
    text = (text or '').strip()
    if text.startswith(_FENCE):
        parts = text.split('\n', 1)
        text = parts[1] if len(parts) > 1 else ''
        if _FENCE in text:
            text = text.rsplit(_FENCE, 1)[0]
    return text.strip()


def parse_decision(text):
    """Accept the model's reply if it is a usable decision; otherwise None."""
    body = _strip_fence(text)
    if not body:
        return None
    # Some models wrap the object in prose; take the outermost braces.
    if not body.startswith('{'):
        start, end = body.find('{'), body.rfind('}')
        if start < 0 or end <= start:
            return None
        body = body[start:end + 1]
    try:
        data = json.loads(body)
    except ValueError:
        return None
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
    return {'tag': tag, 'keep': keep, 'before': before, 'after': after,
            'reason': reason.strip()[:500]}


PROMPT_TEMPLATE = """你是 ArkDPS 的采集日志分诊器，职责是给一个报错事件组打标签并裁剪留存范围。

规则：
- 只做文本判断，不要使用任何工具，不要读取任何文件，不要查找代码。
- 只输出一个 JSON 对象，不要代码围栏，不要解释。

字段：
- tag: root-cause（根因证据）/ signal（可疑但不确定）/ noise（已知良性噪音）/ unknown（信息不足）
- keep: 是否值得长期留存
- before, after: 建议在命中行前后各保留多少行（0-2000）
- reason: 一句话中文说明

以下是事件组摘要（每行为一条记录的类型与关键字段，不是完整内容）：

{summary}
"""


def build_prompt(summary):
    return PROMPT_TEMPLATE.format(summary=summary)


class Arm:
    """One external analyser. ``name`` is 'claude', 'codex' or 'off'."""

    def __init__(self, name='claude', model='opus', timeout=DEFAULT_TIMEOUT,
                 on_error=None):
        self.name = name
        self.model = model
        self.timeout = timeout
        self.on_error = on_error
        self.resolve_error = None
        self.available = name != 'off' and self._command() is not None
        if name != 'off' and not self.available:
            self.resolve_error = '找不到 %s 命令行' % name

    def _command(self):
        """The fixed argv. The prompt is never part of it; see decide()."""
        if self.name == 'claude':
            return _claude_command(self.model)
        if self.name == 'codex':
            return _codex_command(self.model)
        return None

    def decide(self, summary):
        """Return a decision dict, or None when the arm cannot judge."""
        if not self.available:
            return None
        prompt = build_prompt(summary)
        started = time.monotonic()
        try:
            # An empty cwd plus a null device for stdin keep the agent from
            # exploring the caller's directory. The prompt travels on stdin
            # because an argv carrying multi-byte text is truncated by the
            # Windows .cmd shim, which silently drops the payload.
            with tempfile.TemporaryDirectory(prefix='arkdps-arm-') as empty:
                if self.name == 'codex':
                    reply_path = Path(empty) / 'last.txt'
                    command = self._command() + ['--output-last-message', str(reply_path)]
                    proc = subprocess.run(
                        command, input=prompt, capture_output=True, text=True,
                        encoding='utf-8', errors='replace', cwd=empty,
                        env=dict(os.environ), timeout=self.timeout)
                    text = (reply_path.read_text(encoding='utf-8', errors='replace')
                            if reply_path.is_file() else '')
                else:
                    proc = subprocess.run(
                        self._command(), input=prompt, capture_output=True, text=True,
                        encoding='utf-8', errors='replace', cwd=empty,
                        env=dict(os.environ), timeout=self.timeout)
                    text = self._extract_claude(proc.stdout)
        except subprocess.TimeoutExpired:
            self._report('arm %s timed out after %.0f s' % (self.name, self.timeout))
            return None
        except OSError as exc:
            self._report('arm %s could not start: %s' % (self.name, exc))
            return None
        elapsed = time.monotonic() - started
        decision = parse_decision(text)
        if decision is None:
            self._report('arm %s returned no usable decision (%.1f s, exit %s)'
                         % (self.name, elapsed, proc.returncode))
            return None
        decision['arm'] = self.name
        decision['model'] = self.model
        decision['elapsed_seconds'] = round(elapsed, 1)
        return decision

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


def arm_from_config(config, on_error=None):
    return Arm(name=config.get('arm', 'claude'), model=config.get('model', 'opus'),
               timeout=float(config.get('timeout_seconds', DEFAULT_TIMEOUT)),
               on_error=on_error)
