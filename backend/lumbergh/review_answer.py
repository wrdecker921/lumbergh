"""Billy's answer to a review loop that stopped and waits for him: go, stop or pivot.

Nothing else moves such a loop on: not typing in its session, not the session saying another
stage. The answer comes from a card (the Review panel) or from the PC (``lb answer``), and is
kept with the loop and with its change (review_change): which, the text, who, when, where from.

go     the loop carries on where it stopped: findings the session never got, or asked about,
       are handed to it with Billy's words; else the next review runs, told his words. Out of
       rounds, it allows another set. Out of money, it must say a new cost cap, once per
       change.
stop   parked. Nothing runs until a later go or pivot.
pivot  the goal is now the note: it is typed into the session, and the change's goal is
       updated. Its rounds start again; its cost does not. The session says `queued` when it
       is done.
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
    review_events,
    review_loop,
    review_memory,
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


def _in_line(loop: review_loop.Loop) -> bool:
    """Billy said go, and it waits for its turn."""
    went = loop.state != "running" and (loop.answer or {}).get("answer") == "go"
    return went and review_auto.in_line(loop.key)


def _loop_of(session: str) -> review_loop.Loop:
    """The loop an answer for ``session`` is for: its own, or one on a worktree it owns."""
    found = [review_loop.get(session)]
    if owned := review.owned(session):
        found.append(review_loop.get(owned[0]))
    loops = [loop for loop in found if loop]
    loops = [
        loop for loop in loops if loop.state == "running" or not loop.change or _on_its_change(loop)
    ]
    for loop in loops:
        if review_loop.waits_for_billy(loop):
            return loop
    for loop in loops:
        if loop.state != "running" and (review_loop.parked(loop) or _in_line(loop)):
            return loop
    if any(loop.state == "running" for loop in loops):
        raise AnswerError(409, "its review loop is still running; Stop it from its Review panel")
    raise AnswerError(409, f"no review loop of {session} waits for an answer")


def _on_its_change(loop: review_loop.Loop) -> bool:
    return loop.change is not None and review_change.is_of(loop.change, loop.workdir)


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


def needs_cap(loop: review_loop.Loop) -> float | None:
    """The least new cost cap a go must give, or None when there is room for a review."""
    if _settled(loop):
        return None
    return review_loop.cap_needed(loop, review_change.of(loop.workdir).last_cost)


def _raised(loop: review_loop.Loop) -> bool:
    """A loop started by hand has a cap of its own, and so a raise of its own."""
    return any(a.get("cap") is not None for a in loop.answers)


def cap_used(loop: review_loop.Loop) -> bool:
    """The one raise of the cap is spent."""
    return _raised(loop) if not loop.auto else review_change.of(loop.workdir).cap_raised


def _check_cap(loop: review_loop.Loop, cap: float | None) -> None:
    need = needs_cap(loop)
    if cap is None and need is None:
        return
    spent = f"${review_loop.used(loop):.2f} used of ${loop.cost_limit:.2f}"
    if cap_used(loop):
        why = f"{spent}, and the cap was raised once already"
        raise AnswerError(409, f"{why}: stop it, or start a loop by hand with limits of its own")
    least = need or loop.cost_limit
    if cap is None:
        raise AnswerError(409, f"{spent}: a go needs a new cap, at least ${least:.2f}")
    if not (loop.cost_limit < cap and least <= cap <= review_loop.MAX_COST):
        top = f"${review_loop.MAX_COST:.0f}"
        raise AnswerError(400, f"the new cap must be above ${loop.cost_limit:.2f}, at least "
                          f"${least:.2f} and at most {top}")  # fmt: skip


def _go(loop: review_loop.Loop, note: str | None, cap: float | None) -> str:
    if not _settled(loop):
        _check_cap(loop, cap)
        return "the loop carries on"
    if cap is not None:
        raise AnswerError(400, "the reviewer said ship: there is no review left to pay for")
    if note:
        _tell(loop.session, f"Billy's answer to the review loop on {loop.workdir}: go. {note}")
    return "accepted: the reviewer said ship and nothing has changed since"


def _allow(loop: review_loop.Loop, change: review_change.Change, cap: float | None) -> None:
    """Move the limits as a go does, for the loop and, when they are its change's, there."""
    if review_loop.rounds_used(loop) >= loop.max_rounds:
        loop.max_rounds = review_loop.rounds_used(loop) + (loop.rounds_each or loop.max_rounds)
        if loop.auto:
            change.rounds_ok = loop.max_rounds
    if cap is not None:
        loop.cost_limit = cap
        if loop.auto:
            change.cap, change.cap_raised = cap, True


def _waited(loop: review_loop.Loop) -> float | None:
    """How long the loop has waited for Billy: since it ended, or since his last answer when
    that came after (a stop he now takes back). None while it runs."""
    if loop.state == "running" or not loop.finished_at:
        return None
    since = [loop.finished_at] + [a["at"] for a in loop.answers if a.get("at")]
    try:
        last = max(datetime.fromisoformat(s) for s in since)
    except ValueError:
        return None
    return (datetime.now(tz=UTC) - last).total_seconds()


def _check_form(what: str, note: str | None, cap: float | None) -> None:
    if what not in ANSWERS:
        raise AnswerError(400, f"answer with one of: {', '.join(ANSWERS)}")
    if what == "pivot" and not note:
        raise AnswerError(400, "a pivot needs a note: what the goal is now")
    if cap is not None and what != "go":
        raise AnswerError(400, "only a go raises the cost cap")


def answer(
    session: str, what: str, note: str | None, by: str, source: str, cap: float | None = None
) -> dict:
    """Record Billy's answer and act on it. Nothing is recorded when it can't be acted on."""
    note = " ".join((note or "").split())[:NOTE_MAX] or None
    _check_form(what, note, cap)
    with _guard:
        loop = _loop_of(session)
        if _in_line(loop) and what == "go":
            raise AnswerError(409, "it has its go, and waits for its turn")
        if what == "stop" and review_loop.parked(loop):
            raise AnswerError(409, "it is already stopped")
        review_loop.adopt(loop)
        waited = _waited(loop)
        did = "parked; go or pivot carries it on"
        if what == "go":
            did = _go(loop, note, cap)
        elif what == "pivot":
            _tell(loop.session, _pivot_line(loop, note or ""))
            did = "sent to the session, and the goal is updated"
        record = {
            "answer": what,
            "note": note,
            **({"cap": cap} if cap is not None else {}),
            "by": by,
            "from": source,
            "at": datetime.now(tz=UTC).isoformat(),
            "session": loop.session,
        }
        with review_change.edit(loop.workdir) as change:
            change.answers.append(record)
            if what == "pivot":
                change.goal, change.rounds, change.rounds_ok = note, 0, None
            elif what == "go" and not did.startswith("accepted"):
                _allow(loop, change, cap)
            elif what == "stop":
                review_memory.drop(change)
        review_loop.record_answer(loop, record)
        review_events.answered(loop.session, change.branch, what, change.key, waited)
        review_auto.take_out(loop)  # a go he now takes back
        if what == "go" and not did.startswith("accepted"):
            ahead = review_auto.carry_on(loop)
            did += f", {ahead} ahead of it" if ahead else ""
        return {**record, "did": did}
