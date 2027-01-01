"""What belongs to a change (one branch of one repo), across every review loop on it.

A loop is one run; the change is what Billy approves. Its record keeps the goal he last gave
it (a pivot), every answer he gave, with who passed it on, when and from where, and what its
reviews have used: rounds and dollars. `queued`, go and pivot all draw on the same totals, so
saying `queued` again buys nothing. Only Billy moves the limits: a go allows another set of
rounds and can raise the cost cap once; a pivot starts the rounds again. Kept on disk, one
file per change, so a restart keeps them. What a review that a restart cut off had used is
not known: it is not in the total, and its loop says so and asks Billy (review_loop).

A loop started by hand from the Review dialog counts in the totals too, but runs within the
limits typed there: starting one is Billy's own act.

Once the change has landed (in the main checkout's branch or the default branch, squashed or
rebased too), the next work on the same branch is a new change: its totals start at zero. A
branch made from an unlanded one in the same folder carries its record on.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import subprocess
import threading
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import TYPE_CHECKING, Any

from lumbergh import review
from lumbergh.constants import CONFIG_DIR

if TYPE_CHECKING:
    from collections.abc import Iterator

logger = logging.getLogger(__name__)

_guard = threading.RLock()

COST_CAP = 2.0  # dollars per change, until a go raises it


@dataclass
class Change:
    key: str
    repo: str  # the main checkout's folder
    branch: str  # or "detached:<worktree folder>"
    workdir: str = ""
    goal: str | None = None  # what the last pivot said it is now
    rounds: int = 0  # finished reviews, since the start or the last pivot
    rounds_ok: int | None = None  # how many a go has allowed; None: the repo's setting
    cost: float = 0.0  # every reviewer run that said what it cost
    last_cost: float = 0.0  # the last review's: what the next is taken to cost
    cap: float = COST_CAP
    cap_raised: bool = False
    # The loop reviewer's conversation on it (review_memory): id, reviewer, cwd, folder, spent.
    reviewer: dict | None = None
    head: str | None = None  # the folder's commit when the last review was paid for
    tip: str | None = None  # its last commit seen, once it has one of its own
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
    """The change ``workdir`` is on, as it stands now: a new one when the last has landed."""
    with _guard:
        repo, branch = _identity(workdir)
        key = _key(repo, branch)
        change = load(key) or _carried_over(key, repo, branch, workdir)
        if change is None:
            return Change(key=key, repo=repo, branch=branch, workdir=workdir)
        change.workdir = workdir
        return _renewed(change) if _landed(change) else change


def is_of(key: str, workdir: str) -> bool:
    """``key`` is the change ``workdir`` is on (one carried over to a new branch is)."""
    return of(workdir).key == key


def every() -> list[Change]:
    found = []
    for path in sorted(_dir().glob("*.json")):
        with contextlib.suppress(OSError, ValueError, TypeError):
            if change := load(path.stem):
                found.append(change)
    return found


def _carried_over(key: str, repo: str, branch: str, workdir: str) -> Change | None:
    """The record of the branch this one was made from in the same folder, if that work has
    not landed: a new name does not buy a new budget."""
    for old in every():
        if old.repo != repo or old.workdir != workdir:
            continue
        if old.tip:
            same = review._git_ok(workdir, "merge-base", "--is-ancestor", old.tip, "HEAD")
        else:  # reviewed uncommitted, and taken along uncommitted
            same = old.head is not None and old.head == _rev(workdir, "HEAD")
            same = same and not review._git_ok(workdir, "diff", "--quiet", "HEAD")
        if same:
            if _landed(old):
                continue
            from lumbergh import review_loop

            review_loop.change_renamed(old.key, key)
            (_dir() / f"{old.key}.json").unlink(missing_ok=True)
            old.key, old.branch = key, branch
            save(old)
            return old
    return None


def _trunks(workdir: str, repo: str, branch: str) -> list[str]:
    """The commits a change lands in: the main checkout's (prod, on a fork) and the default
    branch's, but never the change's own branch."""
    from lumbergh import review_repos

    found = []
    if repo != review_repos.toplevel(workdir):
        found.append(_rev(repo, "HEAD"))
    default = review._default_branch(workdir)
    if default and default != branch:  # on main itself, origin/main is where it lands
        found.append(_rev(workdir, default))
    return [t for t in found if t]


def _rev(where: str, ref: str) -> str | None:
    try:
        return review._git(where, "rev-parse", "--verify", "--quiet", ref).strip() or None
    except (review.ReviewError, OSError, subprocess.SubprocessError):
        return None


def _in_trunk(workdir: str, repo: str, branch: str, sha: str) -> bool:
    from lumbergh import work_feed

    return any(
        review._git_ok(workdir, "merge-base", "--is-ancestor", sha, trunk)
        or work_feed._shipped_as_patches(workdir, sha, trunk)
        for trunk in _trunks(workdir, repo, branch)
    )


def _landed(change: Change) -> bool:
    where = change.workdir
    seen = change.tip and review._git_ok(where, "cat-file", "-e", change.tip)
    if seen and _in_trunk(where, change.repo, change.branch, str(change.tip)):
        return True
    return _landed_unseen(change)


def _landed_unseen(change: Change) -> bool:
    """Reviewed before it was committed, so no commit of its own was ever seen: it has landed
    when the folder is at a newer commit that is in a trunk, with nothing left uncommitted. On
    a main branch with no remote, committing is landing. Never while a loop on it runs, waits
    for Billy or is stopped: a commit is no answer."""
    from lumbergh import review_loop

    where, head = change.workdir, _rev(change.workdir, "HEAD")
    if not change.head or not head or head == change.head:
        return False
    if change.branch != review._default_branch(where) and (
        change.tip or not _in_trunk(where, change.repo, change.branch, head)
    ):
        return False
    clean = review._git_ok(where, "diff", "--quiet", "HEAD")
    return clean and not review_loop.open_on(change.key)


def _renewed(change: Change) -> Change:
    """Landed: what comes next on this branch is a new change. The answers stay on record."""
    from lumbergh import review_loop, review_memory

    review_memory.drop(change)
    logger.info("review totals of %s start again: its last change has landed", change.branch)
    review_loop.change_landed(change.key)
    fresh = Change(
        key=change.key,
        repo=change.repo,
        branch=change.branch,
        workdir=change.workdir,
        answers=change.answers,
    )
    save(fresh)
    return fresh


def see_tip(change: Change) -> None:
    """Remember the change's last commit, once it has one that no trunk has."""
    head = _rev(change.workdir, "HEAD")
    if not head or head == change.tip:
        return
    if not _in_trunk(change.workdir, change.repo, change.branch, head):
        change.tip = head


def charge(workdir: str, cost: float, review_done: bool) -> None:
    """A reviewer run of a loop on this change ended: count it, on disk, before anything
    else happens."""
    with edit(workdir) as change:
        change.head = _rev(workdir, "HEAD")
        change.cost = round(change.cost + cost, 6)
        if review_done:
            change.rounds += 1
            change.last_cost = cost


def sweep() -> None:
    """At server start: see which changes have landed (a ship of Lumbergh restarts it), and
    forget what a deleted branch had used."""
    for change in every():
        with contextlib.suppress(Exception), _guard:
            if (
                Path(change.workdir or "/nowhere").is_dir()
                and _identity(change.workdir)[1] == change.branch
            ):
                of(change.workdir)
            elif not review._git_ok(
                change.repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{change.branch}"
            ):
                _renewed(change)


def save(change: Change) -> None:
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
        see_tip(change)
        yield change
        save(change)


def goal(workdir: str, asked: str | None) -> str | None:
    """What a reviewer is told was asked: the goal of the last pivot, if there was one, with
    what the change was for before it (``asked``, the PR's text) as background."""
    new = of(workdir).goal
    if not new:
        return asked
    text = f"The user changed the goal during this work. It is now:\n\n{new}"
    return f"{text}\n\nBefore that it was (background only):\n\n{asked}" if asked else text
