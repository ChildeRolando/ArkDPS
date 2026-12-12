"""Interactive selection of which capture directories to watch.

The choice is per run, made by a human at the terminal: several ArkDPS builds
can be installed at once, each writing its own journal, and guessing which one
matters would either miss evidence or drag in stale builds. The menu therefore
shows what discovery found, with enough detail (size, last write, run count) to
choose deliberately.

When stdin is not a terminal there is nobody to ask, so the configured
directories are used unchanged. A background service must never block on a
prompt.
"""
from __future__ import annotations

import sys
from pathlib import Path

import discovery


def _format_row(index, entry):
    runs = entry['runs']
    run_note = ('%d 个 run' % len(runs)) if len(runs) != 1 else '1 个 run'
    return ('  [%d] %-46s %6.1f MB  %-8s  %d 分片  %s'
            % (index, _short(entry['build']), entry['bytes'] / 1024 ** 2,
               discovery.ago(entry['last_write']), entry['parts'], run_note))


def _short(path, width=46):
    text = str(path)
    if len(text) <= width:
        return text
    return '…' + text[-(width - 1):]


def parse_choice(text, count):
    """Read a selection like ``1,3`` / ``1-3`` / ``all`` / ``none``.

    Returns a sorted list of zero-based indices, or None when the input is not
    understood (the caller re-asks rather than guessing).
    """
    text = (text or '').strip().lower()
    if not text:
        return None
    if text in ('all', '*', 'a'):
        return list(range(count))
    if text in ('none', 'n', '-', 'q'):
        return []
    picks = set()
    for piece in text.replace('，', ',').split(','):
        piece = piece.strip()
        if not piece:
            continue
        if '-' in piece[1:]:
            left, _, right = piece.partition('-')
            try:
                start, end = int(left), int(right)
            except ValueError:
                return None
            if start > end or start < 1 or end > count:
                return None
            picks.update(range(start - 1, end))
            continue
        try:
            value = int(piece)
        except ValueError:
            return None
        if not 1 <= value <= count:
            return None
        picks.add(value - 1)
    return sorted(picks)


def choose(candidates, *, input_fn=None, output=None, configured=None):
    """Show the menu and return the chosen directory paths.

    ``configured`` are paths from the config file; they are pre-selected, so
    pressing Enter keeps the previous choice.
    """
    output = output or sys.stdout
    input_fn = input_fn or (lambda prompt: input(prompt))
    if not candidates:
        print('未发现采集目录。请检查 builds 所在的位置，或用 captures 配置项手动指定。',
              file=output)
        return list(configured or [])

    configured_set = {str(Path(path)) for path in (configured or [])}
    # Menu numbers are 1-based; indices are 0-based. Keep them separate so an
    # off-by-one cannot slip into the final selection.
    default_numbers = [number for number, entry in enumerate(candidates, 1)
                       if str(Path(entry['path'])) in configured_set]
    output.write('\n发现的采集目录（按最近写入排序）：\n')
    for number, entry in enumerate(candidates, 1):
        mark = '*' if number in default_numbers else ' '
        output.write('%s%s\n' % (mark, _format_row(number, entry)))
    if default_numbers:
        hint = '默认保留上次的选择（%s）' % ', '.join(str(n) for n in default_numbers)
    else:
        hint = '默认只选最近写入的（1）'
    output.write('\n%s\n' % hint)
    output.write('输入编号选择：1,3 / 1-2 / all / none；回车沿用默认。\n')

    for _attempt in range(5):
        try:
            raw = input_fn('选择> ')
        except (EOFError, KeyboardInterrupt):
            output.write('\n已取消，使用配置里的目录。\n')
            return list(configured or [])
        picks = parse_choice(raw, len(candidates))
        if picks is None and not (raw or '').strip():
            picks = [number - 1 for number in default_numbers] or [0]
        if picks is None:
            output.write('看不懂这个选择，请重试。\n')
            continue
        chosen = [candidates[index]['path'] for index in picks]
        if not chosen:
            output.write('没有选择任何目录。\n')
        return chosen
    output.write('多次输入无效，使用配置里的目录。\n')
    return list(configured or [])


def choose_for_run(roots, *, configured=None, input_fn=None, output=None,
                   budget_seconds=8.0):
    """Discover then ask. Falls back to ``configured`` without a terminal."""
    configured = list(configured or [])
    if not sys.stdin.isatty():
        return configured, []
    candidates, truncated = discovery.discover(
        roots, budget_seconds=budget_seconds, on_error=lambda _e: None)
    if not candidates:
        return configured, []
    if truncated and output is not None:
        output.write('（搜索超时，列表可能不全）\n')
    return choose(candidates, input_fn=input_fn, output=output,
                  configured=configured), candidates
