"""Each session folder's git branch and uncommitted changes, for the dashboard.

Checked in the background at most every REFRESH_SECONDS per folder and served from a
cache, so listing sessions never waits on git. Fast local commands only, each with a
short timeout; a folder that isn't a repo, or a git that is slow or broken, yields
None rather than an error.
"""

import asyncio
import subprocess
import time

REFRESH_SECONDS = 60.0
GIT_TIMEOUT = 3.0

_cache: dict[str, tuple[float, dict | None]] = {}
_refreshing = False


def _git(workdir: str, *args: str) -> str | None:
    try:
        r = subprocess.run(
            ["git", "-C", workdir, *args],
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


def _parse_shortstat(text: str) -> tuple[int, int]:
    """(insertions, deletions) from `git diff --shortstat` output."""
    ins = dels = 0
    for part in text.split(","):
        words = part.split()
        if len(words) >= 2 and words[0].isdigit():
            if words[1].startswith("insertion"):
                ins = int(words[0])
            elif words[1].startswith("deletion"):
                dels = int(words[0])
    return ins, dels


def snapshot(workdir: str) -> dict | None:
    """Branch (or detached short sha) and uncommitted-change counts, or None."""
    if _git(workdir, "rev-parse", "--is-inside-work-tree") is None:
        return None
    branch = (_git(workdir, "branch", "--show-current") or "").strip()
    detached = None
    if not branch:
        detached = (_git(workdir, "rev-parse", "--short", "HEAD") or "").strip() or None
    porcelain = _git(workdir, "status", "--porcelain")
    files = len([line for line in (porcelain or "").splitlines() if line.strip()])
    ins, dels = _parse_shortstat(_git(workdir, "diff", "HEAD", "--shortstat") or "")
    return {
        "branch": branch or None,
        "detached": detached,
        "files": files if porcelain is not None else None,
        "insertions": ins,
        "deletions": dels,
    }


def get(workdir: str | None) -> dict | None:
    if not workdir:
        return None
    entry = _cache.get(workdir)
    return entry[1] if entry else None


def _stale(workdir: str, now: float) -> bool:
    entry = _cache.get(workdir)
    return entry is None or now - entry[0] >= REFRESH_SECONDS


async def refresh_stale(workdirs: list[str]) -> None:
    """Refresh whichever folders are due, one at a time, off the event loop."""
    global _refreshing
    if _refreshing:
        return
    _refreshing = True
    try:
        for w in workdirs:
            if w and _stale(w, time.monotonic()):
                data = await asyncio.to_thread(snapshot, w)
                _cache[w] = (time.monotonic(), data)
    finally:
        _refreshing = False


def clear() -> None:
    _cache.clear()
