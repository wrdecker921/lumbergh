"""`lb stage <session> queued` starts a review loop, where the repo's settings ask for it.

With ``loop`` on for the session's repo (lumbergh.review_repos), saying `queued` puts the
session in line for a review loop on its worktree: the whole change against main,
uncommitted work included, with the repo's reviewer, rounds and checks, and
review_loop.DEFAULT_COST as the cost limit.

One review runs at a time, so the line waits for any running review or loop to end, then
starts the next in the order they arrived. The line is kept on disk: a restart carries on
with it. A session that says `queued` again while its own loop runs stays in line too.
After a clean ship it gets another loop only if the work has moved since the last round
read it. After any other ending (a limit, a failure, his Stop) a new loop would go
around what ended it: `queued` is then refused until the session has had a new prompt.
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
from datetime import datetime
from typing import TYPE_CHECKING

from lumbergh import review, review_loop, review_pr, review_repos, said_stage, work_state
from lumbergh.constants import CONFIG_DIR

if TYPE_CHECKING:
    from pathlib import Path

logger = logging.getLogger(__name__)

POLL_SECONDS = 3.0
NOTHING = "nothing to review: no changes"

# {"session", "at"}, first in line first; "weighed": the end of the loop whose work was
# compared with the folder (_settle).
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


def _leave(session: str, why: str) -> None:
    with _guard:
        before = len(_line)
        _line[:] = [e for e in _line if e["session"] != session]
        if len(_line) != before:
            _save()
            logger.info("queued review of %s: %s", session, why)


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
        _leave(session, f"left the line, it said {stage}")
        return None
    workdir = str(get_session_workdir(session))
    settings, _usable = review_repos.of(review_repos.repo_of(workdir))
    if not settings["loop"]:
        return None
    why = _covered(review_loop.get(session), at)
    if not why and not review_loop.running(session) and _nothing_to_review(workdir):
        why = NOTHING
    if why:
        _refuse(session, at, why)
        return f"no new review loop: {why}"
    with _guard:
        mine = next((e for e in _line if e["session"] == session), None)
        if mine:
            mine["at"] = at  # it keeps its place
        else:
            _line.append({"session": session, "at": at})
        _save()
        place = waiting().index(session)
    _start_worker()
    if review_loop.running(session):
        return "its review loop is running; work that loop does not cover is reviewed after it"
    return f"review loop queued, {place} ahead of it"


def not_coming(session: str, at: float) -> bool:
    """The `queued` said at ``at`` got no place in line for a reason on_stage does not know
    (an outside caller, an error). Where the repo's ``loop`` is on, its card stops showing
    it; elsewhere `queued` is only a said stage and stands. Whether a review was due."""
    from lumbergh.routers.sessions import get_session_workdir

    workdir = str(get_session_workdir(session))
    if not review_repos.of(review_repos.repo_of(workdir))[0]["loop"]:
        return False
    if session not in waiting():  # an earlier request may still have its place
        said_stage.refuse_queued(session, at)
    return True


def resume() -> None:
    """At server start: end the loops the restart cut, then carry on with the line."""
    review_loop.mark_interrupted()
    try:
        data = json.loads(_file().read_text())
        kept = [{"session": str(e["session"]), "at": float(e["at"])} for e in data]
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
            _leave(session, "left the line, the session is gone")
            continue
        loop = review_loop.get(session)
        ended = loop.finished_at if loop and loop.state != "running" else None
        # The folder is read once for each ended loop, not at every look: _start reads it
        # again before anything is paid for.
        if why := _covered(loop, e["at"], weigh=e.get("weighed") != ended):
            _refuse(session, e["at"], why)
        elif ended:
            with _guard:
                for mine in _line:
                    if mine["session"] == session:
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
        # Asked during the loop, or after it by a turn that was already running (a Stop
        # doesn't end the session's turn): nobody has said to go on.
        if at > ended and _prompted_since(loop.session, ended):
            return None
        return "its last loop ended without a clean ship; it needs Billy's word first"
    if weigh and _same_work(loop):
        return "its loop reviewed exactly this work"
    return None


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


def _prompted_since(session: str, ended: float) -> bool:
    from lumbergh.idle_monitor import idle_monitor

    facts = {
        "prompt_at": said_stage.prompt_at(session),
        "input_at": idle_monitor.last_input_at(session),
    }
    return work_state.answered(facts, "loop", ended)


def _overtaken(session: str, last: review_loop.Loop | None) -> bool:
    """What changed while a loop was made ready: the session said another stage, a review
    was started by hand, or a loop on it ran and ended since ``last`` was weighed."""
    return (
        session not in waiting()
        or review.busy()
        or review_loop.any_running()
        or review_loop.get(session) is not last
    )


def _start(entry: dict) -> bool:
    from lumbergh.idle_monitor import idle_monitor

    session = entry["session"]
    if session not in idle_monitor.live_targets():
        return False  # nobody to hand the review to; it keeps its place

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
        cost_limit=review_loop.DEFAULT_COST,
    )
    try:
        settings = _prepare(loop)
        if settings is None:
            return False
        if why := _covered(last, entry["at"]):
            _refuse(session, entry["at"], why)
            return False
        scope = whole_change(loop.workdir)
        if not review.anything_to_review(loop.workdir, scope.commit or "HEAD"):
            _refuse(session, entry["at"], NOTHING)  # it changed while it waited
            return False
        ports = _ports(loop.workdir, settings)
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


def _prepare(loop: review_loop.Loop) -> dict | None:
    """Fill in the loop from its repo's settings; None when it is not to start now."""
    from lumbergh.routers.sessions import get_session_workdir

    loop.workdir = str(get_session_workdir(loop.session))
    settings, usable = review_repos.of(review_repos.repo_of(loop.workdir))
    if not settings["loop"]:
        if usable:
            _leave(loop.session, "left the line, its repo's loop setting is off")
        return None  # a settings file broken by a bad edit does not cost it its place
    loop.max_rounds = settings["rounds"]
    return settings


def _ports(workdir: str, settings: dict) -> review_loop.LivePorts:
    from lumbergh.routers.review import _loop_hand_back

    return review_loop.LivePorts(
        _loop_hand_back,
        reviewer=settings["reviewer"],
        goal=review_pr.goal(review_pr.find(workdir)),
        run_checks=settings["checks"],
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
