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
branch made from an unlanded one in the same folder, or the same one renamed, carries its
record on. Where git can't say whether a change has landed or its branch is gone, the record
and a loop that waits for Billy stay as they are.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import subprocess
import threading
import time
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import TYPE_CHECKING, Any

from lumbergh import review, review_record
from lumbergh.constants import CONFIG_DIR

if TYPE_CHECKING:
    from collections.abc import Iterator

logger = logging.getLogger(__name__)

_guard = threading.RLock()

COST_CAP = 2.0  # dollars per change, until a go raises it
DETACHED = "detached:"  # a change on no branch: this and its worktree's folder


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
    seen: float = 0.0  # when its branch last had this name for sure (edit)
    answers: list[dict] = field(default_factory=list)


def _dir() -> Path:
    return CONFIG_DIR / "reviews" / "changes"


_NO_REPO = ("not a git repository", "cannot change to")


def _identity(workdir: str) -> tuple[str, str]:
    """Raises when git fails in a repo: a guess would be another change, with a new budget."""
    from lumbergh import review_repos

    try:
        branch = review._git(workdir, "branch", "--show-current").strip()
    except review.ReviewError as e:
        if not any(said in str(e) for said in _NO_REPO):
            raise
        folder = str(Path(workdir).resolve())
        return folder, f"{DETACHED}{folder}"
    common = review_repos._rev_parse(workdir, "--git-common-dir")
    top = None if branch else review_repos._rev_parse(workdir, "--show-toplevel")
    if common is None or not (branch or top):
        raise review.ReviewError(f"git can't say which repo {workdir} is of")
    return review_repos.checkout_of(common), branch or f"{DETACHED}{top}"


def _says(where: str, *args: str) -> bool:
    """git's yes or no (exit 0 or 1). Anything else is no answer, and raises."""
    r = subprocess.run(
        ["git", "-C", where, *args], capture_output=True, text=True, timeout=review.GIT_TIMEOUT
    )
    if r.returncode not in (0, 1):
        raise review.ReviewError(f"git {args[0]} could not tell: {r.stderr.strip()[:200]}")
    return r.returncode == 0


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
        if branch in _renamed_to(old, repo):
            same = True
        elif old.tip:
            same = _says(workdir, "cat-file", "-e", old.tip)
            same = same and _says(workdir, "merge-base", "--is-ancestor", old.tip, "HEAD")
        else:  # reviewed uncommitted, and taken along uncommitted
            same = old.head is not None and old.head == _rev(workdir, "HEAD")
            same = same and not review._git_ok(workdir, "diff", "--quiet", "HEAD")
        if same:
            if _landed(old):
                continue
            from lumbergh import review_loop

            review_loop.change_renamed(old.key, key)
            review_record.renamed(old.key, key, branch)
            (_dir() / f"{old.key}.json").unlink(missing_ok=True)
            old.key, old.branch = key, branch
            save(old)
            return old
    return None


def _has_branch(repo: str, branch: str) -> bool:
    return _says(repo, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}")


def _renamed_to(old: Change, repo: str) -> set[str]:
    """The branches that the one of ``old``, now gone, was renamed to since it was last seen:
    `git branch -m` leaves that in the new one's reflog, where it holds even once the commits
    were rewritten. An older entry is of another branch that had the name before."""
    if old.branch.startswith(DETACHED) or _has_branch(repo, old.branch):
        return set()
    log = review._git(
        repo, "log", "-g", "--date=unix", "--format=%gD%x09%gs", "--branches", "--"
    )  # refs/heads/new@{1700000000}<tab>Branch: renamed refs/heads/old to refs/heads/new
    moved = f"Branch: renamed refs/heads/{old.branch} to "
    found = set()
    for line in log.splitlines():
        where, _, said = line.partition("\t")
        name, _, at = where.rpartition("@{")
        if said.startswith(moved) and int(at.rstrip("}")) >= int(old.seen):
            found.add(name.removeprefix("refs/heads/"))
    return found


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
    seen = change.tip and _says(where, "cat-file", "-e", change.tip)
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


def _renewed(change: Change, how: str = "landed") -> Change:
    """Landed (or ``how``: its branch deleted): what comes next on this branch is a new change.
    The answers stay on record, and so does its record of reviews (review_record), closed."""
    from lumbergh import review_loop, review_memory

    review_memory.drop(change)
    review_record.closed(change.key, how)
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


def charge(workdir: str, cost: float, review_done: bool, key: str | None = None) -> None:
    """A reviewer run of a loop on this change ended: count it, on disk, before anything
    else happens. ``key``: the change the loop is on, which pays when git can't say what
    ``workdir`` is on now."""

    def count(change: Change) -> None:
        change.cost = round(change.cost + cost, 6)
        if review_done:
            change.rounds += 1
            change.last_cost = cost

    with _guard:
        try:
            with edit(workdir) as change:
                change.head = _rev(workdir, "HEAD")
                count(change)
        except (review.ReviewError, OSError, subprocess.SubprocessError):
            known = load(key) if key else None
            if known is None:
                raise
            logger.warning("git failed as a review of %s ended", known.branch, exc_info=True)
            count(known)
            save(known)


def _deleted(change: Change) -> bool:
    """Its branch (or, on none, its worktree) is gone for good: not renamed, and with no
    commit of its own left on another branch. Raises when git can't tell."""
    repo = change.repo
    if change.branch.startswith(DETACHED):
        folder = change.branch.removeprefix(DETACHED)
        listed = review._git(repo, "worktree", "list", "--porcelain").splitlines()
        return f"worktree {folder}" not in listed and not Path(folder).is_dir()
    if _has_branch(repo, change.branch):
        return False
    if change.tip and _says(repo, "cat-file", "-e", change.tip):
        if _in_checkout(repo, change.tip):
            return True  # shipped, and deleted after
        if review._git(repo, "for-each-ref", "--contains", change.tip, "refs/heads").strip():
            return False
    renamed = _renamed_to(change, repo)
    # One with commits of its own (``tip``) is done once they landed under its new name.
    return not renamed or bool(
        change.tip and all(_in_checkout(repo, f"refs/heads/{name}") for name in renamed)
    )


def _in_checkout(repo: str, ref: str) -> bool:
    """The main checkout has it, or its change (squashed or rebased)."""
    from lumbergh import work_feed

    sha, head = _rev(repo, ref), _rev(repo, "HEAD")
    if not sha or not head:
        raise review.ReviewError(f"git can't say where {ref} is")
    return _says(repo, "merge-base", "--is-ancestor", sha, head) or work_feed._shipped_as_patches(
        repo, sha, head
    )


def sweep() -> None:
    """At server start: see which changes have landed (a ship of Lumbergh restarts it), and
    forget what a deleted branch had used. What git can't tell stays as it is."""
    for change in every():
        try:
            with _guard:
                if Path(change.workdir or "/nowhere").is_dir():
                    of(change.workdir)  # also carries the record over to a renamed branch
                if load(change.key) and _deleted(change):
                    _renewed(change, "deleted")
        except Exception as e:
            logger.warning("the review record of %s is kept: %s", change.branch, e)
    review_record.sweep()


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
        change.seen = time.time()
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
