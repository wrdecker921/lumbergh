"""`lb stage <session> queued` starts a review loop, where the repo's settings ask for it.

With ``loop`` on for the session's repo (lumbergh.review_repos), saying `queued` puts the
session in line for a review loop on its worktree: the whole change against main,
uncommitted work included, with the repo's reviewer and checks. The rounds and the cost
limit are the change's (review_change), shared by every loop on it: with none left the loop
ends at once, unpaid, and asks Billy.

One review runs at a time, so the line waits for any running review or loop to end, then
starts the next in the order they arrived. The line is kept on disk: a restart carries on
with it. A session that says `queued` again while its own loop runs stays in line too.
After a clean ship it gets another loop only if the work has moved since the last round
read it. After any other ending (a limit, a failure, his Stop) a new loop would go
around what ended it: `queued` is then refused until Billy has answered (review_answer).
His go puts the ended loop itself back in this line, to carry on (carry_on).
With nothing changed there is nothing to review, and no loop. A refused `queued` no longer
shows as the session's stage.

Otherwise a session leaves the line only when its loop starts, when it says another stage
(it is not waiting any more), when someone starts a loop on it by hand, when it is
deleted, or when its repo's ``loop`` is turned off. One whose tmux session is down keeps
its place and lets the others pass.
"""

from __future__ import annotations

import contextlib
import json
import logging
import subprocess
import threading
import time
from datetime import datetime
from typing import TYPE_CHECKING

from lumbergh import (
    review,
    review_change,
    review_loop,
    review_memory,
    review_pr,
    review_repos,
    said_stage,
)
from lumbergh.constants import CONFIG_DIR

if TYPE_CHECKING:
    from pathlib import Path

logger = logging.getLogger(__name__)

POLL_SECONDS = 3.0
NOTHING = "nothing to review: no changes"

# {"session", "at"}, first in line first; "weighed": the end of the loop whose work was
# compared with the folder (_settle); "resume": the key of an ended loop that Billy's go
# carries on, which nothing the session says takes out.
_line: list[dict] = []
_guard = threading.RLock()
_worker: threading.Thread | None = None
_wake = threading.Event()


def _file() -> Path:
    return CONFIG_DIR / "reviews" / "auto_queue.json"


def _save() -> None:
    try:
        path = _file()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(_line))
        tmp.replace(path)
    except OSError:
        logger.warning("could not save the line of queued reviews", exc_info=True)


def waiting() -> list[str]:
    with _guard:
        return [e["session"] for e in _line]


def _key(entry: dict) -> str:
    """The loop an entry is for. A session can have two in line: its own, and one on a
    worktree it owns, which only a go puts there."""
    return entry.get("resume") or entry["session"]


def in_line(key: str) -> bool:
    with _guard:
        return any(_key(e) == key for e in _line)


def carry_on(loop: review_loop.Loop) -> int:
    """Billy said go: put the loop in line to carry on. How many are ahead of it."""
    with _guard:
        _line[:] = [e for e in _line if _key(e) != loop.key]
        _line.append({"session": loop.session, "at": time.time(), "resume": loop.key})
        _save()
        ahead = len(_line) - 1
    _start_worker()
    return ahead


def take_out(loop: review_loop.Loop) -> None:
    """Billy's newest answer replaces the go this loop waited in line with."""
    with _guard:
        if any(e.get("resume") == loop.key for e in _line):
            _leave(loop.key, "left the line, Billy answered again")


def _leave(key: str, why: str, gone: bool = True) -> None:
    """``key``: as _key gives it, a session's name for its own. ``gone``: False leaves a loop that Billy's go carries on where it is."""
    with _guard:
        before = len(_line)
        _line[:] = [e for e in _line if _key(e) != key or (not gone and e.get("resume"))]
        if len(_line) != before:
            _save()
            logger.info("queued review of %s: %s", key, why)


def _refuse(session: str, at: float, why: str) -> None:
    """Out of the line with no loop of its own to come."""
    _leave(session, f"left the line, {why}")
    said_stage.refuse_queued(session, at)


def _nothing_to_review(workdir: str) -> bool:
    try:
        return not review.anything_to_review(workdir, whole_change(workdir).commit or "HEAD")
    except review.ReviewError:
        return False  # why it can't be reviewed is said when its turn comes


def on_stage(session: str, stage: str, at: float) -> str | None:
    """A session said its stage. What that did about a review, in a few words, or None."""
    from lumbergh.routers.sessions import get_session_workdir

    if stage != "queued":
        _leave(session, f"left the line, it said {stage}", gone=False)
        return None
    workdir = str(get_session_workdir(session))
    settings, _usable = review_repos.of(review_repos.repo_of(workdir))
    if not settings["loop"]:
        return None
    if _carrying_on(session):
        return "its review loop is about to carry on, as Billy answered"
    why = _covered(_last_loop(session, workdir), at)
    if not why and not review_loop.running(session) and _nothing_to_review(workdir):
        why = NOTHING
    if why:
        _refuse(session, at, why)
        return f"no new review loop: {why}"
    with _guard:
        mine = next((e for e in _line if _key(e) == session), None)
        if mine:
            mine["at"] = at  # it keeps its place
        else:
            _line.append({"session": session, "at": at})
        _save()
        place = [_key(e) for e in _line].index(session)
    _start_worker()
    if review_loop.running(session):
        return "its review loop is running; work that loop does not cover is reviewed after it"
    return f"review loop queued, {place} ahead of it"


def _carrying_on(session: str) -> bool:
    with _guard:
        return any(e.get("resume") == session for e in _line)


def not_coming(session: str, at: float) -> bool:
    """The `queued` said at ``at`` got no place in line for a reason on_stage does not know
    (an outside caller, an error). Where the repo's ``loop`` is on, its card stops showing
    it; elsewhere `queued` is only a said stage and stands. Whether a review was due."""
    from lumbergh.routers.sessions import get_session_workdir

    workdir = str(get_session_workdir(session))
    if not review_repos.of(review_repos.repo_of(workdir))[0]["loop"]:
        return False
    if not in_line(session):  # an earlier request may still have its place
        said_stage.refuse_queued(session, at)
    return True


def resume() -> None:
    """At server start: end the loops the restart cut, then carry on with the line."""
    review_loop.mark_interrupted()
    review_memory.sweep()
    threading.Thread(target=review_change.sweep, daemon=True, name="review-sweep").start()
    try:
        data = json.loads(_file().read_text())
        kept = [
            {"session": str(e["session"]), "at": float(e["at"])}
            | ({"resume": str(e["resume"])} if e.get("resume") else {})
            for e in data
        ]
    except FileNotFoundError:
        return
    except (OSError, ValueError, TypeError, KeyError):
        logger.warning("could not read the line of queued reviews", exc_info=True)
        return
    with _guard:
        _line[:] = kept
    if kept:
        _start_worker()


def _start_worker() -> None:
    global _worker
    with _guard:
        if _worker is None:
            _worker = threading.Thread(target=_work, daemon=True, name="review-auto")
            _worker.start()
    _wake.set()


def _work() -> None:
    global _worker
    while True:
        _wake.clear()
        try:
            tick()
        except Exception:
            logger.warning("could not start the next queued review", exc_info=True)
        with _guard:
            if not _line:
                _worker = None
                return
        _wake.wait(POLL_SECONDS)


def tick() -> str | None:
    """Start the first in line that can start, if no review is running; its name."""
    _settle()  # even while a review runs: the line is what the board shows
    if review.busy() or review_loop.any_running():
        return None
    with _guard:
        entries = list(_line)
    for entry in entries:
        if _start(entry):
            return entry["session"]
    return None


def _settle() -> None:
    """Take out whoever has nothing to wait for any more."""
    from lumbergh.routers.sessions import get_live_sessions, get_stored_sessions

    known = get_stored_sessions().keys() | get_live_sessions().keys()
    with _guard:
        entries = [dict(e) for e in _line]
    for e in entries:
        session = e["session"]
        if session not in known:
            _leave(_key(e), "left the line, the session is gone")
            continue
        if e.get("resume"):
            continue
        loop = _last_loop(session)
        ended = loop.finished_at if loop and loop.state != "running" else None
        # The folder is read once for each ended loop, not at every look: _start reads it
        # again before anything is paid for.
        if why := _covered(loop, e["at"], weigh=e.get("weighed") != ended):
            _refuse(session, e["at"], why)
        elif ended:
            with _guard:
                for mine in _line:
                    if _key(mine) == session:
                        mine["weighed"] = ended


def _covered(loop: review_loop.Loop | None, at: float, weigh: bool = True) -> str | None:
    """Why a request made at ``at`` needs no loop of its own, given the session's last one.
    ``weigh``: also read the folder, to see whether that loop reviewed this very work."""
    if loop is None or loop.state == "running":
        return None
    if _epoch(loop.started_at) > at:
        return "a loop has run on it since"
    if not loop.finished_at:
        return None
    ended = _epoch(loop.finished_at)
    shipped = (loop.reason or "").startswith("reviewer says ship")
    if not shipped or loop.stop_requested or review_loop.ask(loop):
        said = (loop.answer or {}).get("answer")
        if said == "stop":
            return "Billy stopped it; it needs his go or pivot first"
        if said is None:
            return "its last loop ended without a clean ship; it needs Billy's answer first"
        if not shipped and at > ended:
            return None
    if weigh and _same_work(loop):
        return "its loop reviewed exactly this work"
    return None


def _last_loop(session: str, workdir: str | None = None) -> review_loop.Loop | None:
    """The session's last loop, if it was on the change its folder is on now."""
    from lumbergh.routers.sessions import get_session_workdir

    loop = review_loop.get(session)
    if loop is None or loop.state == "running" or not loop.change:
        return loop
    here = workdir or str(get_session_workdir(session))
    return loop if review_change.is_of(loop.change, here) else None


def _same_work(loop: review_loop.Loop) -> bool:
    """The folder holds exactly what the loop's last round read, and that round read all a
    new loop would: not chosen paths or commits only (no ``work`` then), nor a range that
    starts later."""
    seen = loop.rounds[-1].get("work") if loop.rounds else None
    if not seen or not loop.base or seen != review.work_id(loop.workdir):
        return False
    with contextlib.suppress(review.ReviewError, OSError, subprocess.SubprocessError):
        start = whole_change(loop.workdir).commit or "HEAD"
        if not review._git_ok(loop.workdir, "merge-base", "--is-ancestor", loop.base, start):
            return False
        head, tree = review._git(loop.workdir, "rev-parse", "HEAD", "HEAD^{tree}").split()
        if tree == seen:  # all of it is committed, not only a part
            review_loop.move_verdict(loop, head)
        return True
    return False


def _overtaken(session: str, last: review_loop.Loop | None) -> bool:
    """What changed while a loop was made ready: the session said another stage, a review
    was started by hand, or a loop on it ran and ended since ``last`` was weighed."""
    return (
        not in_line(session)
        or review.busy()
        or review_loop.any_running()
        or review_loop.get(session) is not last
    )


def _start(entry: dict) -> bool:
    from lumbergh.idle_monitor import idle_monitor

    session = entry["session"]
    if session not in idle_monitor.live_targets():
        return False  # nobody to hand the review to; it keeps its place
    if entry.get("resume"):
        return _resume(entry)

    # Its own loop may have ended since _settle looked, by a Stop or a limit: ask again, and
    # below start only while that answer still holds.
    last = review_loop.get(session)
    if last and last.state == "running":
        return False

    loop = review_loop.Loop(
        key=session,
        workdir="",
        session=session,
        max_rounds=1,
        cost_limit=0.0,  # the change's, in _prepare
        auto=True,
    )
    try:
        settings = _prepare(loop)
        if settings is None:
            return False
        scope = whole_change(loop.workdir)
        if why := _not_needed(loop, scope, entry["at"]):
            _refuse(session, entry["at"], why)
            return False
        if why := _no_room(loop):
            return _ask_first(loop, last, scope, why)
        ports = ports_for(loop)
        with _guard:
            if _overtaken(session, last):
                return False
            review_loop.start(loop, ports, scope)
            # Under the same lock, so a `queued` said from now on is a new request.
            _leave(session, "its review loop started")
    except Exception as e:
        if review_loop.running(session):
            return False  # one was started by hand this moment; the next look sees it
        # Say it where Billy looks (needs you) rather than trying again forever.
        logger.warning("queued review of %s could not start", session, exc_info=True)
        review_loop.fail(loop, f"could not start: {getattr(e, 'detail', None) or e}")
        _leave(session, "could not start")
        return False
    return True


def _not_needed(loop: review_loop.Loop, scope: review.Scope, at: float) -> str | None:
    """Asked again when its turn comes: the work may have changed while it waited."""
    if why := _covered(_last_loop(loop.session, loop.workdir), at):
        return why
    return None if review.anything_to_review(loop.workdir, scope.commit or "HEAD") else NOTHING


def _no_room(loop: review_loop.Loop) -> str | None:
    """Why the change has no review left to pay for, before any is started."""
    if loop.prior_rounds >= loop.max_rounds:
        return f"reached {loop.max_rounds} rounds on this change"
    if review_loop.cap_needed(loop, review_change.of(loop.workdir).last_cost):
        spent = f"${loop.prior_cost:.2f} used of ${loop.cost_limit:.2f}"
        return f"cost limit: {spent} on this change, and another round would pass it"
    return None


def _ask_first(loop, last: review_loop.Loop | None, scope: review.Scope, why: str) -> bool:
    """End the loop before it starts, so its card asks Billy."""
    loop.change = review_change.key_of(loop.workdir)
    loop.round, loop.base = loop.prior_rounds, scope.commit
    loop.head = review._git(loop.workdir, "rev-parse", "HEAD").strip()
    with _guard:
        if not _overtaken(loop.session, last):
            review_loop.end(loop, why)
            _leave(loop.session, f"left the line, {why}")
    return False


def _resume(entry: dict) -> bool:
    """Carry on the loop that Billy said go to."""
    session = entry["session"]
    loop = review_loop.get(entry["resume"])
    if loop is None or loop.state == "running" or (loop.answer or {}).get("answer") != "go":
        _leave(entry["resume"], "left the line, its loop was started again by hand")
        return False
    try:
        scope = review.Scope(**(loop.scope or {}))
        if loop.auto or not loop.scope:
            scope = whole_change(loop.workdir)
        ports = ports_for(loop)
        with _guard:
            if review.busy() or review_loop.any_running() or not in_line(loop.key):
                return False
            review_loop.resume(loop, ports, scope)
            _leave(loop.key, "its review loop carries on")
    except Exception as e:
        logger.warning("the review loop of %s could not carry on", session, exc_info=True)
        review_loop.fail(loop, f"could not carry on: {getattr(e, 'detail', None) or e}")
        _leave(loop.key, "could not carry on")
        return False
    return True


def _prepare(loop: review_loop.Loop) -> dict | None:
    """Fill in the loop from its repo's settings; None when it is not to start now."""
    from lumbergh.routers.sessions import get_session_workdir

    loop.workdir = str(get_session_workdir(loop.session))
    settings, usable = review_repos.of(review_repos.repo_of(loop.workdir))
    if not settings["loop"]:
        if usable:
            _leave(loop.session, "left the line, its repo's loop setting is off")
        return None  # a settings file broken by a bad edit does not cost it its place
    change = review_change.of(loop.workdir)
    loop.change = change.key
    loop.rounds_each = settings["rounds"]
    loop.max_rounds = change.rounds_ok or settings["rounds"]
    loop.cost_limit = change.cap
    loop.prior_rounds, loop.prior_cost = change.rounds, change.cost
    loop.reviewer, loop.run_checks = settings["reviewer"], settings["checks"]
    loop.model = settings["model"]
    return settings


def ports_for(loop: review_loop.Loop) -> review_loop.LivePorts:
    """The real world for a loop, as the loop says it was started."""
    from lumbergh.routers.review import _loop_hand_back

    return review_loop.LivePorts(
        _loop_hand_back,
        folder=loop.folder,
        reviewer=loop.reviewer,
        owner=loop.session if loop.folder else None,  # the fixing session's row shows the loop
        goal=review_change.goal(loop.workdir, review_pr.goal(review_pr.find(loop.workdir))),
        run_checks=loop.run_checks,
        model=loop.model,
    )


def _epoch(iso: str) -> float:
    return datetime.fromisoformat(iso).timestamp()


def _merge_base(workdir: str, other: str) -> str | None:
    try:
        return review._git(workdir, "merge-base", other, "HEAD").strip() or None
    except review.ReviewError:
        return None


def whole_change(workdir: str) -> review.Scope:
    """Everything since the branch left main, uncommitted work included, all paths.

    A branch far ahead of main (review.main_base's ``preselect``) is a long-lived fork's:
    there its trunk is what the main checkout has checked out, as on the work board, or
    every review would cover the whole fork. A session in the main checkout itself has no
    such trunk to compare with: far ahead of main, it is refused with a reason."""
    head = review._git(workdir, "rev-parse", "HEAD").strip()
    default = review._default_branch(workdir)
    left_main = _merge_base(workdir, default) if default else None
    if left_main == head:  # nothing committed that main lacks: only uncommitted work
        return review.Scope(kind="since", commit=head, uncommitted=True)
    main = review.main_base(workdir)
    base = main["sha"] if main and main["preselect"] else None
    if base is None:
        repo = review_repos.repo_of(workdir)
        if repo != review_repos.toplevel(workdir):
            base = _merge_base(workdir, review._git(repo, "rev-parse", "HEAD").strip())
    if base is None:  # the main checkout: what it has beyond the default branch
        base = left_main or head
        ahead = review._git(workdir, "rev-list", "--count", f"{base}..HEAD").strip()
        if int(ahead) > review.BRANCH_MAX_COMMITS:
            raise review.ReviewError(
                f"the branch is {ahead} commits ahead of {default}, too many to tell this "
                "change from the rest; use Review changes and pick the range"
            )
    return review.Scope(kind="since", commit=base, uncommitted=True)


def reset() -> None:
    """Forget the line (tests); a running worker sees it empty and ends."""
    with _guard:
        _line.clear()
    _wake.set()
