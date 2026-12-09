"""Finding the capture directories an ArkDPS build writes into.

Each portable build is self-contained: the journal directory is derived from the
package that is running (``collector/runtime/captures`` under that package), so
several installed builds produce several independent capture directories. A tool
that watched only one configured path would silently ignore every other build's
evidence, which is exactly what the journal's whole-file rotation deletes first.

Discovery therefore searches a set of roots for anything that looks like a build
and reports each candidate with enough detail for a human to choose between them.
"""
from __future__ import annotations

import os
import time
from pathlib import Path

# A capture directory is always this shape under a build. Matching the shape
# rather than a package name keeps renamed or versioned folders discoverable.
CAPTURE_SUFFIX = ('collector', 'runtime', 'captures')
# Deep enough for an extra nesting level like
# `Desktop/ArkDPS-1.0.0-rc.60/ArkDPS-1.0.0-rc.60-win-x64/ArkDPS/collector/runtime/captures`,
# which is six levels below Desktop.
MAX_DEPTH = 7

# Directories that cannot contain a build and are expensive to walk.
SKIP_NAMES = frozenset((
    'node_modules', '.git', '__pycache__', '.venv', 'venv', 'site-packages',
    '$RECYCLE.BIN', 'System Volume Information', 'Windows', 'WinSxS',
    'ProgramData', 'Program Files', 'Program Files (x86)', '.cache', 'dist',
    'build', 'obj', 'bin',
))


def is_capture_dir(path):
    path = Path(path)
    return path.is_dir() and path.name == 'captures' and \
        path.parent.name == 'runtime' and path.parent.parent.name == 'collector'


def summarise(directory):
    """Describe one capture directory well enough to choose between several."""
    directory = Path(directory)
    parts = []
    try:
        for entry in directory.iterdir():
            if entry.is_file() and entry.name.endswith('.jsonl'):
                parts.append(entry)
    except OSError:
        pass
    total = 0
    newest = None
    newest_time = 0.0
    for part in parts:
        try:
            stat = part.stat()
        except OSError:
            continue
        total += stat.st_size
        if stat.st_mtime > newest_time:
            newest_time = stat.st_mtime
            newest = part.name
    runs = sorted({name.rsplit('-part-', 1)[0] for name in (p.name for p in parts)})
    return {
        'path': str(directory),
        'build': _build_of(directory),
        'parts': len(parts),
        'bytes': total,
        'runs': runs,
        'newest': newest,
        'last_write': newest_time,
    }


def _build_of(directory):
    """The build root, i.e. the directory that contains ``collector``."""
    try:
        return str(Path(directory).parents[2])
    except IndexError:
        return str(directory)


def discover(roots, *, max_depth=MAX_DEPTH, budget_seconds=10.0, on_error=None):
    """Every capture directory under ``roots``, one entry per directory.

    Directories are walked with a depth cap and a wall-clock budget: a root like
    a whole drive can hold millions of entries, and a menu that appears after two
    minutes is worse than one that lists what it found in ten seconds. Symlinks
    are not followed — ``is_dir`` on a junction can loop, and none are expected.
    """
    seen = {}
    deadline = time.monotonic() + max(0.1, budget_seconds)
    truncated = False
    for root in roots:
        if time.monotonic() > deadline:
            truncated = True
            break
        root = Path(root)
        if not root.is_dir():
            continue
        base_depth = len(root.parts)
        for current, subdirectories, _files in os.walk(root):
            if time.monotonic() > deadline:
                truncated = True
                break
            here = Path(current)
            depth = len(here.parts) - base_depth
            if depth >= max_depth:
                subdirectories[:] = []
            else:
                subdirectories[:] = [name for name in subdirectories
                                     if name not in SKIP_NAMES]
            if is_capture_dir(here):
                subdirectories[:] = []
                key = str(here.resolve()) if here.exists() else str(here)
                if key not in seen:
                    try:
                        seen[key] = summarise(here)
                    except Exception as exc:
                        if on_error is not None:
                            on_error(exc)
        if truncated:
            break
    entries = sorted(seen.values(), key=lambda item: item['last_write'], reverse=True)
    return entries, truncated


def default_roots():
    """Where builds are likely to sit when the user does not say otherwise.

    Deliberately narrow. Walking a whole drive to look for a build takes minutes
    on a large disk and drags in unrelated copies, so only the places a person
    actually unzips a portable package are searched. ``discover --roots`` widens
    this when needed.
    """
    home = Path.home()
    candidates = [home / 'Desktop', home / 'Downloads', home / 'Documents']
    return [candidate for candidate in candidates if candidate.is_dir()]


def ago(timestamp):
    """A short relative age, for the selection menu."""
    if not timestamp:
        return '—'
    delta = max(0, int(time.time() - timestamp))
    if delta < 60:
        return '%d 秒前' % delta
    if delta < 3600:
        return '%d 分钟前' % (delta // 60)
    if delta < 86400:
        return '%d 小时前' % (delta // 3600)
    return '%d 天前' % (delta // 86400)
