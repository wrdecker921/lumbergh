"""Find every git worktree Lumbergh can know about, read-only.

Repos come from three places: every stored session's workdir (live or not), the
worktree registry, and the configured repo search directory (two levels deep).
For each repo, `git worktree list` gives its linked worktrees. Nothing is changed:
unlike worktrees.reconcile, stale registry rows are left alone.

Bounded so a big home directory can't make it slow: at most MAX_DIRS directories
are looked at while searching, at most MAX_REPOS repos are listed, and the result
is cached for CACHE_SECONDS.
"""

import logging
import os
import time
from pathlib import Path

from lumbergh import worktrees
from lumbergh.git_utils import list_worktrees

logger = logging.getLogger(__name__)

MAX_DIRS = 400
MAX_REPOS = 80
SEARCH_DEPTH = 2
CACHE_SECONDS = 30.0
_SKIP = {"node_modules", ".venv", "venv", "__pycache__", ".cache", ".git"}

_cache: tuple[float, dict] | None = None


def _main_checkout(path: Path) -> Path | None:
    """The main checkout of the repo containing ``path``, or None if not a repo."""
    if not path.is_dir():
        return None
    try:
        return worktrees.parent_repo_of(path).resolve()
    except Exception:
        return None


def _search(root: Path) -> tuple[set[Path], bool]:
    """Main checkouts (a .git *directory*) up to SEARCH_DEPTH below ``root``."""
    found: set[Path] = set()
    seen = 0
    frontier = [(root, 0)]
    while frontier:
        d, depth = frontier.pop()
        seen += 1
        if seen > MAX_DIRS:
            return found, True
        if (d / ".git").is_dir():
            found.add(d.resolve())
            continue
        if depth >= SEARCH_DEPTH:
            continue
        try:
            with os.scandir(d) as it:
                frontier.extend(
                    (Path(e.path), depth + 1)
                    for e in it
                    if e.is_dir(follow_symlinks=False)
                    and not e.name.startswith(".")
                    and e.name not in _SKIP
                )
        except OSError:
            continue
    return found, False


def _known_repos(
    stored_sessions: dict[str, dict], search_dir: str | None
) -> tuple[list[Path], bool]:
    repos: set[Path] = set()
    for meta in stored_sessions.values():
        repo = _main_checkout(Path(meta.get("workdir") or "/nonexistent"))
        if repo:
            repos.add(repo)
    repos |= {
        Path(r["parent_repo"]).resolve() for r in worktrees.all_entries() if r.get("parent_repo")
    }
    capped = False
    if search_dir:
        found, capped = _search(Path(search_dir).expanduser())
        repos |= found
    ordered = sorted(repos)
    if len(ordered) > MAX_REPOS:
        return ordered[:MAX_REPOS], True
    return ordered, capped


def _rows_for(repo: Path, live: dict[str, dict]) -> list[dict]:
    try:
        listed = list_worktrees(repo)
    except Exception:
        logger.debug("could not list worktrees of %s", repo, exc_info=True)
        return []
    rows = []
    for wt in listed:
        path = Path(wt.path).resolve()
        if path == repo:
            continue
        session, agent = worktrees._live_session_for(path, live)
        rows.append(
            {
                "path": str(path),
                "repo": repo.name,
                "parent_repo": str(repo),
                "branch": wt.branch,
                "session": session,
                "agent": agent,
                "state": "active" if session else "orphan",
            }
        )
    return rows


def scan(stored_sessions: dict[str, dict], live: dict[str, dict], search_dir: str | None) -> dict:
    global _cache
    now = time.monotonic()
    if _cache and now - _cache[0] < CACHE_SECONDS:
        return _cache[1]
    repos, capped = _known_repos(stored_sessions, search_dir)
    rows = [row for repo in repos for row in _rows_for(repo, live)]
    result = {"worktrees": rows, "repos_scanned": len(repos), "capped": capped}
    _cache = (now, result)
    return result


def clear_cache() -> None:
    global _cache
    _cache = None
