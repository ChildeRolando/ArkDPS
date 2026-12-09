"""Model arms: an investigation agent that judges one kept episode.

An arm is an external agent process. It is deliberately a subprocess, not an
HTTP client:

* a subprocess is easy to kill, easy to time out, and cannot wedge the caller;
* swapping arms is a config change, not a code change;
* its tools and working directory can be bounded without touching our process.

The arm is no longer a five-second classifier. A useful verdict needs the
project's own vocabulary and the rest of the episode, so the agent runs inside
the repository with Read/Grep/Glob/Bash, is pointed at the semantics table and
the triage database, and may take minutes. That is acceptable because the arm
never sits on the capture path: rules keep evidence synchronously, and a failed
or slow call costs a label, never a record.

Only three outcomes are possible: a parsed decision, ``None`` ("not judged"),
or a timeout. No failure mode may drop a record.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

# A real investigation reads docs, queries the database and greps the code.
# The user accepted minutes per seed; this is the hard ceiling, not a target.
DEFAULT_TIMEOUT = 300.0

TAGS = ('root-cause', 'signal', 'noise', 'unknown')

# The agent may inspect the repository and the database, but must not change
# either. Bash is needed for the triage CLI and ad-hoc SQLite queries.
ALLOWED_TOOLS = ('Read', 'Grep', 'Glob', 'Bash')
DENIED_TOOLS = ('Write', 'Edit', 'NotebookEdit', 'WebFetch', 'WebSearch', 'Task')

_FENCE = '```'

_HERE = Path(__file__).resolve().parent
REPO_ROOT = _HERE.parents[1]  # tools/log_triage -> repository root
CLI_PATH = _HERE / 'cli.py'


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
            '--tools', ','.join(ALLOWED_TOOLS),
            '--allowedTools', ','.join(ALLOWED_TOOLS),
            '--disallowedTools', ','.join(DENIED_TOOLS),
            '--model', model, '-p']


def _codex_command(model, workspace):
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
    # parsing the progress narration codex prints. The read-only sandbox is
    # codex's equivalent of the denied write tools above.
    return [exe, 'exec', '--sandbox', 'read-only', '--ephemeral',
            '--skip-git-repo-check', '--color', 'never',
            '-C', str(workspace), '--output-last-message']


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


PROMPT_TEMPLATE = """你是 ArkDPS 的日志分诊 Agent。任务：调查一个已留存的事件组（seed），
判断它是不是值得继续追的故障证据，给出结论、置信度和证据。

## 项目背景
ArkDPS 是明日方舟 DPS 统计工具，WPF 桌面 + Python 采集进程。采集侧通过 Frida / ArkPie
读取游戏状态，把观测、生命周期、原生诊断和错误写进 JSONL 采集日志。日志按 64 MiB 分片，
目录上限 512 MiB，超限时整文件删除最旧的；分诊工具先把规则命中的事件组压缩留存进
SQLite，再由你判断。规则命中只表示"值得保留"，不代表一定是 bug。

## 本次 seed
%(seed)s

## 必须阅读（按顺序；至少读完前两份再下结论）
- docs/log-event-semantics.md   事件类型、字段、错误码、生命周期、查询方法
- tools/log_triage/README.md    分诊库结构、规则、命令
- docs/desktop-runtime.md       WPF/Python 所有权边界与断连恢复
- docs/event-capture.md         观察器与事件采集边界
- docs/statistics-core.md       统计口径（判断是否影响统计时）
- tools/log_triage/rules.json   规则定义（什么会被留存）

## 可用数据与查询方式（只读）
仓库根目录：%(workspace)s
数据库：%(database)s
CLI：%(python)s %(cli)s

常用命令（在仓库根目录执行）：
  %(python)s %(cli)s annotations
  %(python)s %(cli)s episode <kept id> --table kept
  %(python)s %(cli)s context <kept id> --before 60 --after 60
  %(python)s %(cli)s search "<关键字>" --table raw --limit 50
  %(python)s %(cli)s search "<关键字>" --table kept --limit 50

`context` 按 seed 的分片和行号打印原始 JSON 窗口（单条超过 --max-chars 才截断），是看
"日志原话"的首选。需要自定义查询就直接只读打开同一个数据库；`raw.body` 是 zlib 压缩的
原始 JSON。搜索时优先用记录里的 code、error_type、kind、generation、sequence。

## 调查要求
1. 先读语义表和相关文档，弄清这条记录在系统里的位置，再判断它是不是异常。
2. 用 context 看 seed 前后的原始记录，至少覆盖同一 run 内前后 60 行；重点看
   lifecycle_state、gap、read_error、diagnostic、reason、code。
3. 用 search 找同一 run 的关联记录（相同 code、error_type、generation、sequence）。
4. 用 Grep/Read 在代码里找到产生这条记录的路径（kind、code、错误串），确认它是
   已知良性重试、真实失败，还是信息不足。
5. 结论必须有证据：关键判断给出来源（文档路径、代码 file:line、或 raw 行号）。
6. 只在证据支持时下结论；不要为了打标签而猜。

## 工具约束
- 只读。不要修改、创建、删除任何文件；不要写数据库；不要访问网络。
- 工具调用控制在 30 次以内。
- 最终回复只输出一个 JSON 对象，不要代码围栏，不要解释。

## 输出格式
{
  "tag": "root-cause | signal | noise | unknown",
  "keep": true,
  "before": 200,
  "after": 40,
  "confidence": 0.0,
  "cause": "一句话结论",
  "evidence": [{"source": "docs/... 或 文件:行 或 raw 行号", "note": "这条证据说明什么"}],
  "related_ids": [1234],
  "reason": "为什么这样判（中文，一句话）"
}

tag/keep/before/after/reason 必填；confidence/cause/evidence/related_ids 可选。
root-cause = 有证据指向真实根因；signal = 可疑但无法定论；noise = 已知良性；
unknown = 信息不足，需要在 reason 里写明还缺什么。

## 事件组摘要（行号 + 类型 + 关键字段；不是全文，全文用 context 查）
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


def build_prompt(summary, *, workspace=REPO_ROOT, database='', cli_path=CLI_PATH,
                 python=None, seed=None):
    return PROMPT_TEMPLATE % {
        'seed': _seed_block(seed),
        'workspace': workspace,
        'database': database or '（未配置）',
        'python': python or sys.executable,
        'cli': cli_path,
        'summary': summary,
    }


class Arm:
    """One external analyser. ``name`` is 'claude', 'codex' or 'off'."""

    def __init__(self, name='claude', model='opus', timeout=DEFAULT_TIMEOUT,
                 workspace=None, database=None,
                 cli_path=None, python=None, on_error=None):
        self.name = name
        self.model = model
        self.timeout = timeout
        self.workspace = Path(workspace) if workspace else REPO_ROOT
        self.database = str(database) if database else ''
        self.cli_path = Path(cli_path) if cli_path else CLI_PATH
        self.python = python or sys.executable
        self.on_error = on_error
        self.resolve_error = None
        self._proc = None
        self.available = name != 'off' and self._command() is not None \
            and self.workspace.is_dir()
        if name != 'off' and not self.available:
            if not self.workspace.is_dir():
                self.resolve_error = '找不到项目目录 %s' % self.workspace
            else:
                self.resolve_error = '找不到 %s 命令行' % name

    def _command(self):
        """The fixed argv. The prompt is never part of it; see decide()."""
        if self.name == 'claude':
            return _claude_command(self.model)
        if self.name == 'codex':
            return _codex_command(self.model, self.workspace)
        return None

    def cancel(self):
        """Terminate an in-flight call; the analyser calls this on shutdown."""
        proc = self._proc
        if proc is None or proc.poll() is not None:
            return
        try:
            if os.name == 'nt':
                # The agent's Bash tools are child processes; terminate the
                # whole tree or the CLI dies and the tool subprocess survives.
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
        prompt = build_prompt(summary, workspace=self.workspace,
                              database=self.database, cli_path=self.cli_path,
                              python=self.python, seed=seed)
        started = time.monotonic()
        reply_path = None
        write_errors = []
        with tempfile.TemporaryDirectory(prefix='arkdps-arm-') as scratch:
            command = self._command()
            if self.name == 'codex':
                reply_path = Path(scratch) / 'last.txt'
                command = command + [str(reply_path)]
            try:
                proc = subprocess.Popen(
                    command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, text=True, encoding='utf-8',
                    errors='replace', cwd=str(self.workspace),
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
            if reply_path is not None and reply_path.is_file():
                text = reply_path.read_text(encoding='utf-8', errors='replace')
            elif self.name == 'codex':
                text = stdout or ''
            else:
                text = self._extract_claude(stdout)
        elapsed = time.monotonic() - started
        decision = parse_decision(text)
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


def arm_from_config(config, on_error=None, *, database=None, workspace=None):
    return Arm(name=config.get('arm', 'claude'), model=config.get('model', 'opus'),
               timeout=float(config.get('timeout_seconds', DEFAULT_TIMEOUT)),
               workspace=workspace or config.get('workspace'),
               database=database or config.get('database'),
               on_error=on_error)
