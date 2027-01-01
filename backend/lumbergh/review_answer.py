"""Billy's answer to a review loop that stopped and waits for him: go, stop or pivot.

Nothing else moves such a loop on: not typing in its session, not the session saying another
stage. The answer comes from a card (the Review panel) or from the PC (``lb answer``), and is
kept with the loop and with its change (review_change): which, the text, who, when, where from.

go     the loop carries on where it stopped: findings the session never got, or asked about,
       are handed to it with Billy's words; else the next review runs, told his words.
stop   parked. Nothing runs until a later go or pivot.
pivot  the goal is now the note: it is typed into the session, and the change's goal is
       updated. The session says `queued` when it is done.
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime

from lumbergh import (
    agent_restart,
    hook_state,
    review,
    review_auto,
    review_change,
    review_loop,
    review_repos,
)
from lumbergh.idle_detector import SessionState
from lumbergh.idle_monitor import idle_monitor, tmux_ref
from lumbergh.tmux_pty import send_text

ANSWERS = ("go", "stop", "pivot")
NOTE_MAX = 2000
_guard = threading.Lock()  # two answers at once: the second sees the first


class AnswerError(Exception):
    def __init__(self, status: int, why: str):
        super().__init__(why)
        self.status = status


def _loop_of(session: str) -> review_loop.Loop:
    """The loop an answer for ``session`` is for: its own, or one on a worktree it owns."""
    found = [review_loop.get(session)]
    if owned := review.owned(session):
        found.append(review_loop.get(owned[0]))
    loops = [loop for loop in found if loop]
    for loop in loops:
        if review_loop.waits_for_billy(loop):
            return loop
    for loop in loops:
        if loop.state != "running" and review_loop.parked(loop):
            return loop
    if any(loop.state == "running" for loop in loops):
        raise AnswerError(409, "its review loop is still running; Stop it from its Review panel")
    raise AnswerError(409, f"no review loop of {session} waits for an answer")


def free_to_type(session: str) -> str | None:
    """Why Billy's words can't be typed into ``session`` now, or None. A turn that ended by
    asking him something shows as blocked; his answer is what it waits for. A permission
    prompt also shows as blocked, and typing there could approve it."""
    if session not in idle_monitor.live_targets():
        return f"{session} is not running"
    if agent_restart.restart_blocker(tmux_ref(session)) == "no agent is running in this session":
        return f"{session} has no Claude running"
    state = idle_monitor.get_state(session)
    if state is SessionState.IDLE:
        return None
    if state is SessionState.BLOCKED and hook_state.asked_in_reply(session):
        return None
    if state is SessionState.BLOCKED:
        return f"{session} is waiting at a prompt; answer that in its terminal first"
    return f"{session} is {state.value}; answer again when it is idle"


def _tell(session: str, line: str) -> None:
    if why := free_to_type(session):
        raise AnswerError(409, f"not recorded: {why}")
    if not send_text(tmux_ref(session), line):
        raise AnswerError(500, f"not recorded: could not type into {session}")
    idle_monitor.note_input(session)


def _pivot_line(loop: review_loop.Loop, note: str) -> str:
    last = loop.rounds[-1].get("path") if loop.rounds else None
    line = f"Billy's answer to the review loop on {loop.workdir}: pivot. The goal is now: {note} "
    line += f"Change the work there to fit it, in {loop.workdir} only, and commit. "
    if last:
        line += f"The last review is at {last}; fix what you confirm of it and still applies. "
    if loop.key == loop.session and review_repos.of(review_repos.repo_of(loop.workdir))[0]["loop"]:
        line += f"When done, run `lb stage {loop.session} queued` for a fresh review. "
    return line + "Never push and never ship."


def _settled(loop: review_loop.Loop) -> bool:
    """The reviewer said ship, and the folder still holds what it read: a go accepts what was
    left open, and there is nothing to pay another review for."""
    if not (loop.reason or "").startswith("reviewer says ship") or not loop.rounds:
        return False
    last = loop.rounds[-1]
    if last.get("work"):
        return last["work"] == review.work_id(loop.workdir)
    try:
        return last.get("head") == review._git(loop.workdir, "rev-parse", "HEAD").strip()
    except review.ReviewError:
        return False


def _go(loop: review_loop.Loop, note: str | None) -> str:
    if not _settled(loop):
        return "the loop carries on"
    if note:
        _tell(loop.session, f"Billy's answer to the review loop on {loop.workdir}: go. {note}")
    return "accepted: the reviewer said ship and nothing has changed since"


def answer(session: str, what: str, note: str | None, by: str, source: str) -> dict:
    """Record Billy's answer and act on it. Nothing is recorded when it can't be acted on."""
    note = " ".join((note or "").split())[:NOTE_MAX] or None
    if what not in ANSWERS:
        raise AnswerError(400, f"answer with one of: {', '.join(ANSWERS)}")
    if what == "pivot" and not note:
        raise AnswerError(400, "a pivot needs a note: what the goal is now")
    with _guard:
        loop = _loop_of(session)
        if what == "stop" and not review_loop.waits_for_billy(loop):
            raise AnswerError(409, "it is already stopped")
        did = "parked; go or pivot carries it on"
        if what == "go":
            did = _go(loop, note)
        elif what == "pivot":
            _tell(loop.session, _pivot_line(loop, note or ""))
            did = "sent to the session, and the goal is updated"
        record = {
            "answer": what,
            "note": note,
            "by": by,
            "from": source,
            "at": datetime.now(tz=UTC).isoformat(),
            "session": loop.session,
        }
        with review_change.edit(loop.workdir) as change:
            change.answers.append(record)
            if what == "pivot":
                change.goal = note
        review_loop.record_answer(loop, record)
        if what == "go" and not did.startswith("accepted"):
            ahead = review_auto.carry_on(loop)
            did += f", {ahead} ahead of it" if ahead else ""
        return {**record, "did": did}
