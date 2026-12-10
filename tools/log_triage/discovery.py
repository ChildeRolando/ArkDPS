"""Finding the capture directories an ArkDPS build writes into.

Each portable build is self-contained: the journal directory is derived from the
package that is running (``collector/runtime/captures`` under that package), so
several installed builds produce several independent capture directories. A tool
that watched only one configured path would silently ignore every other build's
evidence, which is exactly what the journal's whole-file rotation deletes first.

Discovery runs in two stages rather than walking to ``captures`` everywhere:

1. **Shallow hunt for build candidates.** Walk each root a few levels and stop at
   anything that looks like an ArkDPS package — a directory whose name mentions
   ArkDPS, or one that already contains ``collector``. This is cheap because it
   ends at the build, not at the journal deep inside it.
2. **Deep search inside each candidate.** Only inside a confirmed candidate is a
   full-depth walk for ``collector/runtime/captures`` performed.

Two stages matter: portable packages are often unzipped two or three levels inside
another folder, and a depth cap tuned for the shallow hunt would miss them, while
walking every unrelated directory to full depth is what made a whole-drive search
take minutes.
"""
from __future__ import annotations

import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# How deep to look for build candidates before giving up on a branch.
CANDIDATE_DEPTH = 3
# How deep to look for the journal once a candidate has been identified. Generous,
# because it only ever runs inside a known ArkDPS tree.
CAPTURE_DEPTH = 8
# Down to this depth, visit the most recently touched directories first. When a
# huge root (a multi-hundred-checkout workspace) runs out of budget, the newest
# work is the part worth having scanned; alphabetical order would cut it last.
SORT_DEPTH = 3

# Directories that cannot contain a build and are expensive to walk.
SKIP_NAMES = frozenset((
    'node_modules', '.git', '__pycache__', '.venv', 'venv', 'site-packages',
    '$RECYCLE.BIN', 'System Volume Information', 'Windows', 'WinSxS',
    'ProgramData', 'Program Files', 'Program Files (x86)', '.cache',
))


def is_capture_dir(path):
    path = Path(path)
    return path.is_dir() and path.name == 'captures' and \
        path.parent.name == 'runtime' and path.parent.parent.name == 'collector'


def looks_like_build(path):
    """A directory worth searching deeply for a journal.

    Either its name says ArkDPS, or it directly contains ``collector`` — which is
    exactly what a portable package root looks like. Name matching is
    case-insensitive so renamed copies such as ``arkdps-rc60-test`` still count.
    """
    path = Path(path)
    try:
        if 'arkdps' in path.name.casefold():
            return True
        return (path / 'collector').is_dir()
    except OSError:
        return False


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


def _walk(root, max_depth, deadline, on_dir):
    """Walk ``root`` to ``max_depth``, calling ``on_dir(path, subdirs)``.

    Returns False when the time budget ran out. ``on_dir`` may prune by mutating
    the ``subdirs`` list it is given.
    """
    root = Path(root)
    if not root.is_dir():
        return True
    base_depth = len(root.parts)
    for current, subdirectories, _files in os.walk(root):
        if time.monotonic() > deadline:
            return False
        here = Path(current)
        depth = len(here.parts) - base_depth
        if depth >= max_depth:
            subdirectories[:] = []
        else:
            subdirectories[:] = [name for name in subdirectories
                                 if name not in SKIP_NAMES]
            if depth < SORT_DEPTH:
                subdirectories.sort(key=lambda name: _mtime(here / name),
                                    reverse=True)
        if on_dir(here, subdirectories) is False:
            return True
    return True


def _mtime(path):
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def find_candidates(roots, *, max_depth=CANDIDATE_DEPTH, budget_seconds=6.0,
                    on_error=None):
    """Stage one: shallow hunt for directories that look like an ArkDPS build.

    Returns ``(candidates, truncated)``. A candidate stops the walk at itself: it
    is the build, and there is no reason to keep descending from here in this
    stage. Nested copies (a build inside a build) are still found, because a
    candidate is only pruned after it has been recorded.
    """
    found = []
    deadline = time.monotonic() + max(0.1, budget_seconds)
    truncated = False

    def visit(path, subdirectories):
        if looks_like_build(path):
            found.append(path)
            # Stop here: stage two searches inside the build, deeper than this
            # shallow hunt is allowed to go.
            subdirectories[:] = []

    for root in roots:
        if time.monotonic() > deadline:
            truncated = True
            break
        try:
            completed = _walk(root, max_depth, deadline, visit)
        except OSError as exc:
            if on_error is not None:
                on_error(exc)
            continue
        if not completed:
            truncated = True
            break
    # A build nested inside another candidate would be pruned by the outer one;
    # keep root-level discovery intact but drop duplicates.
    unique = []
    seen = set()
    for path in found:
        key = str(path)
        if key not in seen:
            seen.add(key)
            unique.append(path)
    return unique, truncated


def find_captures(candidate, *, max_depth=CAPTURE_DEPTH, budget_seconds=10.0,
                  on_error=None):
    """Stage two: search one confirmed build for its journal directory."""
    found = []
    deadline = time.monotonic() + max(0.1, budget_seconds)
    truncated = False

    def visit(path, subdirectories):
        # A build root is any directory holding ``collector/``; its journal, if
        # any, is at ``collector/runtime/captures``. os.walk already told us the
        # child names, so this costs no extra stat on the ~99% of directories
        # that are not builds. Once found, prune the whole build: everything
        # below is package payload (embedded Python, the desktop app).
        if 'collector' in subdirectories:
            target = path / 'collector' / 'runtime' / 'captures'
            if is_capture_dir(target):
                found.append(target)
                subdirectories[:] = []

    try:
        completed = _walk(candidate, max_depth, deadline, visit)
    except OSError as exc:
        if on_error is not None:
            on_error(exc)
        completed = True
    if not completed:
        truncated = True
    return found, truncated


def _discover_root(root, candidate_depth, budget_seconds, on_error):
    """Stage one and two for a single root, under its own deadline."""
    deadline = time.monotonic() + max(0.1, budget_seconds)
    candidates, truncated = find_candidates(
        [root], max_depth=candidate_depth,
        budget_seconds=min(6.0, budget_seconds), on_error=on_error)

    found = {}
    for candidate in candidates:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            truncated = True
            break
        captures, search_truncated = find_captures(
            candidate, budget_seconds=remaining, on_error=on_error)
        truncated = truncated or search_truncated
        for capture in captures:
            key = str(capture)
            if key in found:
                continue
            try:
                found[key] = summarise(capture)
            except Exception as exc:
                if on_error is not None:
                    on_error(exc)
    return list(found.values()), truncated


def discover(roots, *, max_depth=None, budget_seconds=8.0, on_error=None,
             truncated_roots=None):
    """Every capture directory under ``roots``, one entry per directory.

    Two stages: a shallow hunt for build candidates, then a deep search inside
    each candidate only. ``max_depth`` overrides the shallow stage when a caller
    wants to look deeper before deciding what counts as a candidate.

    Each root gets its own wall-clock budget and runs concurrently, so one huge
    working tree (a multica workspace holds hundreds of task checkouts) cannot
    starve the small ones — and the whole call still finishes in about one
    budget, not one budget per root. Symlinks are not followed: ``is_dir`` on a
    junction can loop, and none are expected. ``on_error`` may be called from
    several threads. When ``truncated_roots`` is a list, the roots that ran out
    of budget are appended to it, so a caller can say which one was cut short.
    """
    candidate_depth = CANDIDATE_DEPTH if max_depth is None else max_depth
    roots = list(roots)
    if not roots:
        return [], False

    def run(root):
        try:
            return _discover_root(root, candidate_depth, budget_seconds, on_error)
        except Exception as exc:  # a broken root must not take the others down
            if on_error is not None:
                on_error(exc)
            return [], True

    if len(roots) == 1:
        results = [run(roots[0])]
    else:
        with ThreadPoolExecutor(max_workers=min(8, len(roots))) as pool:
            results = list(pool.map(run, roots))

    seen = {}
    truncated = False
    for root, (entries, root_truncated) in zip(roots, results):
        truncated = truncated or root_truncated
        if root_truncated and truncated_roots is not None:
            truncated_roots.append(root)
        for entry in entries:
            seen.setdefault(entry['path'], entry)

    entries = sorted(seen.values(), key=lambda item: item['last_write'], reverse=True)
    return entries, truncated


#: Where this machine's builds live. Deliberately a fixed, small list: the
#: user's desktops plus the agent working trees that unzip portable packages.
#: Nothing else is searched, so startup stays predictable no matter how large
#: the rest of the disk is. ``discover --roots`` or ``discover_roots`` in the
#: config overrides it.
_BASE_ROOTS = (
    '~/Desktop',
    'E:/Desktop',
    'D:/AgentWorkspaces/Multica/desktop-api.multica.ai',
    'E:/文档/ChatGPT/ArkDPS',
)


def shell_desktop():
    """The desktop Windows actually uses, which is often redirected to E:.

    ``~/Desktop`` is only ``%USERPROFILE%\\Desktop``; when the shell folder was
    moved, that path can be empty while the real desktop lives elsewhere. The
    frontline trial lost the current build for exactly this reason.
    """
    if os.name != 'nt':
        return None
    try:
        import winreg
        with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r'Software\Microsoft\Windows\CurrentVersion\Explorer'
                r'\User Shell Folders') as key:
            value, _kind = winreg.QueryValueEx(key, 'Desktop')
        return Path(os.path.expandvars(str(value)))
    except (OSError, ValueError):
        return None


def _default_root_values():
    values = list(_BASE_ROOTS)
    desktop = shell_desktop()
    if desktop is not None:
        values.insert(0, str(desktop))
    return tuple(values)


DEFAULT_ROOTS = _default_root_values()


def default_roots():
    """The working directories this machine keeps ArkDPS builds in.

    Only existing directories are returned, so a machine without the E: drive
    simply gets a shorter list rather than errors. The redirected shell desktop
    is included explicitly instead of assuming ``~/Desktop``.
    """
    roots = []
    seen = set()
    for item in DEFAULT_ROOTS:
        path = Path(item).expanduser()
        try:
            if not path.is_dir():
                continue
            identity = os.path.normcase(str(path.resolve()))
        except OSError:
            continue
        if identity in seen:
            continue
        seen.add(identity)
        roots.append(path)
    return roots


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
