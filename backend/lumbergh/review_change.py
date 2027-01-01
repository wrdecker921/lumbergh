"""What belongs to a change (one branch of one repo), across every review loop on it.

A loop is one run; the change is what Billy approves. Its record keeps the goal he last gave
it (a pivot), and every answer he gave, with who passed it on, when and from where. Kept on
disk, one file per change, so a restart loses nothing.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import subprocess
import threading
from dataclasses import asdict, dataclass, field, fields
from typing import TYPE_CHECKING, Any

from lumbergh import review
from lumbergh.constants import CONFIG_DIR

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

logger = logging.getLogger(__name__)

_guard = threading.RLock()


@dataclass
class Change:
    key: str
    repo: str  # the main checkout's folder
    branch: str  # or "detached:<worktree folder>"
    goal: str | None = None  # what the last pivot said it is now
    answers: list[dict] = field(default_factory=list)


def _dir() -> Path:
    return CONFIG_DIR / "reviews" / "changes"


def _identity(workdir: str) -> tuple[str, str]:
    from lumbergh import review_repos

    branch = ""
    with contextlib.suppress(review.ReviewError, OSError, subprocess.SubprocessError):
        branch = review._git(workdir, "branch", "--show-current").strip()
    return review_repos.repo_of(workdir), branch or f"detached:{review_repos.toplevel(workdir)}"


def _key(repo: str, branch: str) -> str:
    return hashlib.sha256(f"{repo}\0{branch}".encode()).hexdigest()[:20]


def key_of(workdir: str) -> str:
    return _key(*_identity(workdir))


def load(key: str) -> Change | None:
    """The record of a change; None when it has none. One that can't be read is an error, not
    a fresh start: what it holds is a limit."""
    try:
        data: dict[str, Any] = json.loads((_dir() / f"{key}.json").read_text())
    except FileNotFoundError:
        return None
    known = {f.name for f in fields(Change)}
    return Change(**{k: v for k, v in data.items() if k in known})


def of(workdir: str) -> Change:
    repo, branch = _identity(workdir)
    key = _key(repo, branch)
    return load(key) or Change(key=key, repo=repo, branch=branch)


def _save(change: Change) -> None:
    path = _dir() / f"{change.key}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(asdict(change)))
    tmp.replace(path)


@contextlib.contextmanager
def edit(workdir: str) -> Iterator[Change]:
    """The change ``workdir`` is on, saved when the block ends without an error."""
    with _guard:
        change = of(workdir)
        yield change
        _save(change)


def goal(workdir: str, asked: str | None) -> str | None:
    """What a reviewer is told was asked: the goal of the last pivot, if there was one, with
    what the change was for before it (``asked``, the PR's text) as background."""
    new = of(workdir).goal
    if not new:
        return asked
    text = f"The user changed the goal during this work. It is now:\n\n{new}"
    return f"{text}\n\nBefore that it was (background only):\n\n{asked}" if asked else text
