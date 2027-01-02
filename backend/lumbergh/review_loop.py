"""Review loops: a fresh review, the session fixes what it confirms, a fresh review again,
until the reviewer says ship or a limit the user set is reached.

One round = one review (the existing path, lumbergh.review) + one hand-back that asks the
session to verify each finding and fix only the ones it confirms, with a commit per fix.
Round 2 onward reviews the whole change since the loop began and is told the earlier
findings, so the same review is also the re-check (fixed, still open or worse) - no
separate re-check run, which would double the reviewer cost.

Every way out ends the loop with a plain reason, and nothing here ever pushes or ships:
the reviewer says ship (a ship that still lists findings first hands them back to confirm or
reject, changing nothing, so they are not lost); the round limit; the cost limit (or the next round would pass
it); the session asks for Billy's decision (NEEDS FROM BILLY), rejects every finding,
commits nothing, or does not answer in time; the review fails; Stop. A loop running
when the server stops comes back as interrupted.

A loop that ended needing Billy waits for his recorded answer (review_answer) and nothing
else: after a go the same loop carries on (resume), its rounds and findings kept.

The cost limit counts the reviewer runs only - the cost Claude reports for each review.
The working session's own turns while fixing are not included: Claude Code does not
report a cost for an interactive turn, only tokens in its transcript. On a Max plan the
figure is plan usage at list price, not money charged.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Protocol
from urllib.parse import quote

from lumbergh import (
    review,
    review_change,
    review_events,
    review_memory,
    review_record,
    review_reply,
)
from lumbergh.last_reply import billy_list

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger(__name__)

MAX_ROUNDS = 5
MAX_COST = 20.0
DEFAULT_COST = review_change.COST_CAP  # the dialog's default
POLL_SECONDS = 3.0
REVIEW_TIMEOUT = review.TIMEOUT_SECONDS + 300
IDLE_TIMEOUT = 600  # waiting for the session to be idle enough to take the hand-back
ANSWER_TIMEOUT = 1800  # waiting for the session's answer after the hand-back
NOTE_MAX = 3000


class LoopError(Exception):
    pass


class NotIdleError(Exception):
    """The session can't take the hand-back yet (busy); try again shortly."""


@dataclass
class Loop:
    key: str  # the review job key: a session name, or folder-<hash>
    workdir: str
    session: str  # who answers and fixes
    max_rounds: int
    cost_limit: float
    state: str = "running"  # running | done | interrupted
    reason: str | None = None
    cost: float = 0.0
    base: str | None = None  # where round 1's review started; later rounds review since it
    rounds: list[dict] = field(default_factory=list)
    started_at: str = field(default_factory=lambda: datetime.now(tz=UTC).isoformat())
    finished_at: str | None = None
    stop_requested: bool = False
    # What a running loop waits for now, shown on the page and the session's row: "the
    # review", "the session to be idle" (it takes the hand-back only then), "the
    # session's answer"; None once it ends.
    waiting: str | None = None
    round: int = 0  # the round it is in, or stopped in (its review may not have finished)
    # Billy's answer to how it ended (review_answer), None while it waits for one; and every
    # answer it got, since a go carries the same loop on.
    answer: dict | None = None
    answers: list[dict] = field(default_factory=list)
    # A go's words are still to be told to the session (or its next hand-back is).
    answering: bool = False
    change: str | None = None  # review_change.Change.key
    # What the change had used before this loop (review_change): a loop `queued` starts has
    # the change's limits, so max_rounds and cost_limit count these in. 0 for one started by
    # hand, which has limits of its own.
    prior_rounds: int = 0
    prior_cost: float = 0.0
    rounds_each: int = 0  # how many rounds more a go allows; 0: max_rounds
    # A reviewer run is under way whose cost is not counted yet; and how many such runs a
    # server restart cut off: what they used is not known.
    unpaid: bool = False
    uncounted: int = 0
    head: str | None = None  # the work that waits, when it ended before any review of it
    # How it was started, to carry it on the same way after a go.
    auto: bool = False  # by `lb stage queued` (review_auto), not by hand
    reviewer: str = review.DEFAULT_REVIEWER
    model: str | None = None  # None: the reviewer's own
    run_checks: bool = True
    folder: str | None = None
    scope: dict | None = None


class Ports(Protocol):
    def start_review(self, key: str, workdir: str, note: str | None, scope: review.Scope): ...
    def job(self, key: str) -> review.Job | None: ...
    def hand_back(self, key: str, session: str, prompt: str) -> None: ...
    def reopen(self, key: str) -> None: ...
    def response(self, job: review.Job) -> str: ...
    def reply(
        self, workdir: str, prompt: str, budget: float, should_stop: Callable[[], bool]
    ) -> tuple[str, float | None]: ...
    def head(self, workdir: str) -> str: ...
    def sleep(self, seconds: float) -> None: ...
    def now(self) -> float: ...


_loops: dict[str, Loop] = {}
_guard = threading.Lock()


def _dir() -> Path:
    from lumbergh.constants import CONFIG_DIR

    return CONFIG_DIR / "reviews" / "loops"


def _save(loop: Loop) -> None:
    try:
        d = _dir()
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{loop.key}.json").write_text(json.dumps(asdict(loop)))
    except OSError:
        logger.warning("could not save the review loop for %s", loop.key, exc_info=True)


def get(key: str) -> Loop | None:
    loop = _loops.get(key)
    if loop is None:
        try:
            data = json.loads((_dir() / f"{key}.json").read_text())
            loop = Loop(**data)
        except (OSError, ValueError, TypeError):
            return None
        if "answer" not in data:
            _answered_before(loop)
        if loop.state == "running":  # the server stopped mid-loop
            loop.state, loop.reason = "interrupted", "the server restarted during the loop"
            loop.waiting = None
            loop.finished_at = loop.finished_at or datetime.now(tz=UTC).isoformat()
            if loop.unpaid:
                loop.reason += ", cutting off a review whose cost is not known or counted"
            # Once: a new time at every restart would ask Billy again what he answered.
            _save(loop)
        if loop.unpaid:
            loop.unpaid, loop.uncounted = False, loop.uncounted + 1
            _save(loop)
        _loops[key] = loop
    return loop


def _answered_before(loop: Loop) -> None:
    """A loop saved before answers were recorded: a prompt after its end was the answer
    then, and it must not ask again now."""
    from lumbergh import said_stage

    prompt = said_stage.prompt_at(loop.session) if loop.state != "running" else None
    ended = datetime.fromisoformat(loop.finished_at).timestamp() if loop.finished_at else None
    if prompt and ended and prompt > ended:
        at = datetime.fromtimestamp(prompt, tz=UTC).isoformat()
        loop.answer = {"answer": "typed", "note": None, "by": None, "from": None, "at": at}
    if loop.state != "running":
        _save(loop)  # once: a prompt from now on is no answer


def mark_interrupted() -> None:
    """At server start: end every loop the last server left running. Left to the first
    look at it (a board, a review page), the end came after a reply Billy had sent in
    between, and his go-ahead then read as older than the question."""
    try:
        keys = [p.stem for p in _dir().glob("*.json")]
    except OSError:
        return
    for key in keys:
        get(key)


def move_verdict(loop: Loop, head: str) -> None:
    """The work the last round reviewed is now committed as ``head``: its verdict holds
    there, so the card does not show it as unreviewed."""
    if loop.rounds and loop.rounds[-1].get("head") != head:
        loop.rounds[-1]["head"] = head
        _save(loop)


def as_dict(loop: Loop | None) -> dict | None:
    return asdict(loop) if loop else None


def running(key: str) -> bool:
    loop = _loops.get(key)
    return bool(loop and loop.state == "running")


def any_running() -> bool:
    """Some review loop is between or inside its rounds, in any folder or session."""
    return any(loop.state == "running" for loop in list(_loops.values()))


def request_stop(key: str) -> bool:
    loop = _loops.get(key)
    if not loop or loop.state != "running":
        return False
    loop.stop_requested = True
    return True


def check_limits(max_rounds: int, cost_limit: float) -> None:
    if not 1 <= max_rounds <= MAX_ROUNDS:
        raise LoopError(f"rounds must be 1 to {MAX_ROUNDS}")
    if not 0 < cost_limit <= MAX_COST:
        raise LoopError(f"the cost limit must be above $0 and at most ${MAX_COST:.0f}")


def handback_prompt(path: str, round_no: int, max_rounds: int, folder: str) -> str:
    text = " ".join(review.template("loop_handback.md").split())
    return f"Mode: loop, round {round_no} of {max_rounds}. " + (
        text.replace("{path}", path)
        .replace("{folder}", folder)
        .replace("{id}", review.review_id(path))
        .replace("{round}", str(round_no))
        .replace("{max}", str(max_rounds))
    )


MODE_SHIPPED = "Mode: loop finished, reviewer says ship, confirm or reject only"


def shipped_prompt(path: str, folder: str) -> str:
    """The hand-back of a ship verdict that still lists findings: check them, change nothing."""
    text = " ".join(review.template("loop_shipped.md").split())
    return f"{MODE_SHIPPED}. " + (
        text.replace("{path}", path)
        .replace("{folder}", folder)
        .replace("{id}", review.review_id(path))
    )


def _cap(text: str, n: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1] + "…"


def _billys_words(loop: Loop) -> str:
    """What Billy said with each go, for the session and every review after it."""
    said = [
        f"after round {a.get('round') or 0} he said go"
        + (f": {a['note']}" if a.get("note") else "")
        for a in loop.answers
        if a["answer"] == "go"
    ]
    return f"Billy, the user, was asked and answered: {'; '.join(said)}." if said else ""


def _answer_for_session(loop: Loop) -> str:
    words = _billys_words(loop) if loop.answering else ""
    if not words:
        return ""
    return f" {words} Do what he says about these findings and about what you asked him."


def _finding_note(r: dict, f: dict, cap: int = 300) -> str:
    """One earlier finding for the next reviewer: the session's answer, and the reviewer's
    reply when there was one. ``cap`` shortens each free-text part."""
    a = {x["id"]: x for x in r.get("answers", [])}.get(f["id"])
    said = f" - session: {a['verdict']}, {_cap(a['evidence'], cap)}" if a else ""
    o = r.get("outcomes", {}).get(f["id"])
    why = _cap(o["why"], cap) if o else ""
    if o and o["state"] == "withdrawn":
        said += f"; reviewer withdrew it ({why}): do not raise it again without new evidence"
    elif o and o.get("stood", True):
        said += (
            f"; disputed, now with Billy ({why}): do not raise it again, and do not count it "
            "against the verdict"
        )
    elif o:
        said += f"; the reviewer did not weigh the session's answer ({why}): judge it afresh"
    label = _cap(review.finding_label(f), cap)
    return f"Round {r['round']} {f['id']} ({f.get('severity')}): {label}{said}"


NOTE_CAPS = (300, 120, 60, 25)  # shorter and shorter, so every finding of a round fits


def _round_note(r: dict, room: int) -> str | None:
    """A round's findings within ``room``: every id and outcome, shortened as needed;
    None when even the shortest form does not fit."""
    for cap in NOTE_CAPS:
        block = "\n".join(_finding_note(r, f, cap) for f in r.get("findings", []))
        if len(block) <= room:
            return block
    return None


def used(loop: Loop) -> float:
    """Dollars counted against cost_limit."""
    return loop.prior_cost + loop.cost


def rounds_used(loop: Loop) -> int:
    return loop.prior_rounds + len(loop.rounds)


def _charge(loop: Loop, cost: float | None, review_done: bool = False) -> None:
    loop.cost += cost or 0.0
    loop.unpaid = False
    _save(loop)
    if loop.change:
        review_change.charge(loop.workdir, cost or 0.0, review_done, loop.change)


def _review_ended(
    loop: Loop, job: review.Job, run: review_events.Run | None, round_done: bool = False
) -> None:
    """Count a review that is over, then tell the work feed, with the totals it made."""
    try:
        _charge(loop, job.cost_usd, review_done=round_done)
    finally:
        if run:
            run.finish_loop(job)


def _charge_later(loop: Loop, job: review.Job, run: review_events.Run | None) -> None:
    """The loop stopped waiting for a review that still runs: it is paid for all the same."""

    def wait() -> None:
        while job.state == "running":
            time.sleep(0.2)
        try:
            _review_ended(loop, job, run)
        except Exception:
            logger.warning("could not count a review of %s", loop.key, exc_info=True)

    threading.Thread(target=wait, daemon=True, name=f"review-cost-{loop.key}").start()


def cap_needed(loop: Loop, last_cost: float) -> float | None:
    """The least cost limit a go needs for one more review, when this one has no room."""
    last = (loop.rounds[-1].get("cost") if loop.rounds else None) or last_cost
    need = used(loop) + last
    return (
        round(need + 0.005, 2) if need > loop.cost_limit or used(loop) >= loop.cost_limit else None
    )


def _recheck_note(loop: Loop) -> str:
    """What round N+1's reviewer is told about the earlier rounds: the instructions
    first, then the rounds; when it must be cut, the newest rounds are kept whole (every
    finding and outcome, shortened) and the oldest are left out."""
    head = (
        f"This is round {rounds_used(loop) + 1} of a review loop. The session was asked to "
        "fix only the findings it confirmed, with a commit each. For each earlier finding "
        "below say whether it is now fixed, still open or worse, then list any new issues "
        "as usual. " + review.RERAISE + ' (A finding marked "judge it afresh" was not '
        "weighed: judge it on the code.) Earlier findings and the session's answers:"
    )
    blocks: list[str] = []
    size = len(head)
    for r in reversed(loop.rounds):
        if not r.get("findings"):
            continue
        block = _round_note(r, NOTE_MAX - 60 - size - 1)  # room for the "left out" line
        if block is None:
            blocks.append(f"(earlier rounds left out: {r['round']} and before)")
            break
        blocks.append(block)
        size += len(block) + 1
    return "\n".join([head, *reversed(blocks)])


def _waiting(loop: Loop, what: str) -> None:
    loop.waiting = what
    _save(loop)


def _wait(loop: Loop, ports: Ports, done, timeout: float) -> bool:
    """Poll until done() or the timeout; False on timeout or a stop request."""
    end = ports.now() + timeout
    while True:
        if loop.stop_requested:
            return False
        if done():
            return True
        if ports.now() >= end:
            return False
        ports.sleep(POLL_SECONDS)


def drive(
    loop: Loop,
    ports: Ports,
    scope: review.Scope,
    review_timeout: float = REVIEW_TIMEOUT,
    idle_timeout: float = IDLE_TIMEOUT,
    answer_timeout: float = ANSWER_TIMEOUT,
) -> Loop:
    """Run the loop to its end (in the caller's thread). Always leaves it finished."""
    _loops[loop.key] = loop
    _save(loop)
    try:
        why = _carry_on(loop, ports, idle_timeout, answer_timeout) if loop.answering else None
        loop.reason = why or _rounds(
            loop, ports, scope, review_timeout, idle_timeout, answer_timeout
        )
    except Exception as e:  # never leave a ghost loop running
        logger.warning("review loop for %s failed", loop.key, exc_info=True)
        loop.reason = f"the loop failed: {e}"
    if loop.stop_requested and not loop.reason.startswith("reviewer says ship"):
        loop.reason = "stopped by you"
    disputed = _disputed(loop)
    if disputed:
        n = len(disputed)
        blockers = sum(1 for sev in disputed.values() if sev == "blocker")
        loop.reason += f"; {n} disputed finding{'s need' if n != 1 else ' needs'} you" + (
            f" ({blockers} blocker{'s' if blockers != 1 else ''})" if blockers else ""
        )
    cut = loop.rounds[-1].get("cut", 0) if loop.rounds else 0
    if cut:  # never let a verdict stand for files the reviewer did not see
        loop.reason += f"; {cut} file{'s' if cut != 1 else ''} not fully reviewed (too big)"
    if loop.stop_requested and loop.change:
        try:
            review_memory.forget(loop.workdir)
        except Exception:  # an unreadable record must not leave the loop running
            logger.warning("could not drop the reviewer's memory of %s", loop.key, exc_info=True)
    loop.waiting = None
    # The time first: whoever sees the loop ended must find when (review_auto._covered).
    loop.finished_at = datetime.now(tz=UTC).isoformat()
    loop.state = "done"
    _save(loop)
    logger.info(
        "review loop for %s ended after %d rounds: %s", loop.key, len(loop.rounds), loop.reason
    )
    return loop


def _carry_on(loop, ports, idle_timeout, answer_timeout) -> str | None:
    """After a go: what the last round left with the session comes first. Findings it never
    got, never answered, or asked Billy about are handed to it with his words. None to go on
    to the next review."""
    last = loop.rounds[-1] if loop.rounds else None
    if not last or last.get("verdict") == "ship" or not last.get("findings"):
        return None
    if "answers" in last and not last.get("asks"):
        return None
    job = ports.job(loop.key)
    if not job or job.path != last.get("path"):
        return None  # another review has run here since: the next round tells it all
    for stale in ("answers", "asks", "outcomes", "head_after"):
        last.pop(stale, None)
    ports.reopen(loop.key)
    return _fix(loop, ports, job, idle_timeout, answer_timeout)


def _rounds(loop, ports, scope, review_timeout, idle_timeout, answer_timeout) -> str:
    """Round after round until one returns why the loop ends."""
    while True:
        if loop.stop_requested:
            return "stopped by you"
        job, why = _review(loop, ports, scope, review_timeout)
        if why and job is not None:  # a ship that still lists findings
            return _ship_left(loop, ports, job, why, idle_timeout, answer_timeout)
        if why:
            return why
        why = _fix(loop, ports, job, idle_timeout, answer_timeout)
        if why:
            return why


def _review(loop, ports, scope, timeout) -> tuple[review.Job | None, str | None]:
    """One fresh review; (the job, None) to go on, or (None, why the loop ends)."""
    n = loop.round = rounds_used(loop) + 1
    first = not loop.rounds
    if first:
        note, this_scope = _billys_words(loop) or None, scope
    else:
        note = "\n".join(filter(None, [_billys_words(loop), _recheck_note(loop)]))
        this_scope = review.Scope(
            kind="since", commit=loop.base, uncommitted=scope.uncommitted, paths=scope.paths
        )
    _waiting(loop, "the review")
    ports.start_review(loop.key, loop.workdir, note, this_scope)
    run = review_events.take(loop.key)
    loop.unpaid = True
    _save(loop)
    if not _wait(loop, ports, lambda: ports.job(loop.key).state != "running", timeout):
        _charge_later(loop, ports.job(loop.key), run)
        return None, _stopped_or(loop, "the review did not finish in time")
    job = ports.job(loop.key)
    if job.state != "ready":
        why = f"the review failed: {job.error or job.state}"
        try:
            _review_ended(loop, job, run)
        except Exception as e:  # what went wrong first is what Billy needs to read
            logger.warning("could not count a review of %s", loop.key, exc_info=True)
            why += f"; its cost is not in the change's total ({e})"
        return None, why
    if first:
        loop.base = job.base
    verdict = review.summarize(job.review or "")["verdict"]
    loop.rounds.append(
        {
            "round": n,
            "path": job.path,
            "verdict": verdict,
            "cost": job.cost_usd,
            "findings": job.findings,
            "head": job.head,
            "cut": len(job.cut_files),
            "work": job.work,
            "run_id": run.run_id if run else None,  # who the hand-back is from
        }
    )
    _review_ended(loop, job, run, round_done=True)
    if verdict == "ship":
        done = f"reviewer says ship after {n} round{'s' if n > 1 else ''}"
        return (job if job.findings else None), done
    if loop.stop_requested:
        return None, "stopped by you"
    if n >= loop.max_rounds:
        return None, f"reached {loop.max_rounds} rounds; the last review's findings are still open"
    if used(loop) + (job.cost_usd or 0.0) > loop.cost_limit:  # judged before any fixing
        return None, (
            f"cost limit: ${used(loop):.2f} used of ${loop.cost_limit:.2f}, and another "
            "round would pass it; the last review's findings are still open"
        )
    return job, None


def _fix(loop, ports, job, idle_timeout, answer_timeout) -> str | None:
    """Hand the review back and wait for the answer; None to go on to the next round."""
    entry = loop.rounds[-1]
    prompt = handback_prompt(job.path, entry["round"], loop.max_rounds, loop.workdir)
    prompt += _answer_for_session(loop)

    def try_send(prompt=prompt):
        try:
            ports.hand_back(loop.key, loop.session, prompt)
        except NotIdleError:
            return False
        loop.answering = False
        return True

    _waiting(loop, "the session to be idle")
    if not _wait(loop, ports, try_send, idle_timeout):
        return _stopped_or(loop, "the session never got idle to take the review")
    _waiting(loop, "the session's answer")
    if not _wait(loop, ports, lambda: ports.job(loop.key).state == "answered", answer_timeout):
        return _stopped_or(loop, "no answer from the session in time")
    job = ports.job(loop.key)
    text = ports.response(job)
    entry["answers"] = job.answers
    entry["head_after"] = ports.head(loop.workdir)
    entry["asks"] = billy_list(text)
    _save(loop)
    _reply(loop, ports, job, entry)
    review_record.round_answered(loop.change, entry)
    if loop.stop_requested:
        return "stopped by you"
    if entry["asks"]:
        return "the session needs your decision (NEEDS FROM BILLY)"
    if job.answers and all(a["verdict"] == "wrong" for a in job.answers):
        out = list(entry.get("outcomes", {}).values())
        withdrawn = sum(1 for o in out if o["state"] == "withdrawn")
        return (
            "the session rejected every finding; the reviewer withdrew "
            f"{withdrawn}, disputed {len(out) - withdrawn}"
        )
    if entry["head_after"] == job.head:
        return "the session made no new commits this round"
    if used(loop) + (job.cost_usd or 0.0) > loop.cost_limit:  # the reply may have used it
        return (
            f"cost limit: ${used(loop):.2f} used of ${loop.cost_limit:.2f}, and another "
            "round would pass it"
        )
    return None


def _disputed(loop: Loop) -> dict[str, str | None]:
    """The disputed findings that still need Billy, once each (by what they say), with
    severity: every one the reviewer stood by, and the unweighed ones of the last round
    only (an earlier round's were judged afresh by the rounds after it)."""
    out: dict[str, str | None] = {}
    for n, r in enumerate(loop.rounds, 1):
        for f in r.get("findings", []):
            o = r.get("outcomes", {}).get(f["id"])
            if not o or o["state"] != "disputed":
                continue
            if o.get("stood", True) or n == len(loop.rounds):
                out.setdefault(review.finding_label(f), f.get("severity"))
    return out


def _reply(loop: Loop, ports: Ports, job, entry: dict) -> None:
    """The reviewer's one reply to the findings the session called wrong or unsure:
    each is withdrawn, or disputed (it stands, or no reply) and goes to Billy."""
    items = review_reply.contested(job.findings, entry.get("answers") or [])
    if not items:
        return
    ids = [i["id"] for i in items]
    budget = review_reply.budget_for(loop.cost_limit - used(loop))
    if budget < review_reply.REPLY_MIN_USD:
        entry["reply_skipped"] = "cost limit"
        entry["outcomes"] = {
            i: {"state": "disputed", "stood": False, "why": "no reply: cost limit"} for i in ids
        }
        _save(loop)
        return
    loop.unpaid = True
    _waiting(loop, "the reviewer's reply")
    try:
        text, cost = ports.reply(
            loop.workdir,
            review_reply.prompt(job.review or "", items),
            budget,
            lambda: loop.stop_requested,
        )
        entry["outcomes"] = review_reply.parse(text, ids)
    except review.ReviewError as e:
        cost = getattr(e, "cost", None)
        entry["outcomes"] = {
            i: {"state": "disputed", "stood": False, "why": f"no reply: {e}"} for i in ids
        }
    entry["reply_cost"] = cost
    _charge(loop, cost)


def _ship_left(loop, ports, job, done, idle_timeout, answer_timeout) -> str:
    """A ship verdict with findings left: hand them back to confirm or reject, changing
    nothing, so they are not lost when the loop ends. Returns why the loop ended."""
    entry = loop.rounds[-1]
    n = len(job.findings)
    left = f"{done}; {n} finding{'s' if n != 1 else ''} left, handed back"
    prompt = shipped_prompt(job.path, loop.workdir)

    not_sent = f"{done}; {n} finding{'s' if n != 1 else ''} left, not handed back"
    failed: list[str] = []

    def try_send():
        try:
            ports.hand_back(loop.key, loop.session, prompt)
            loop.answering = False
            return True
        except NotIdleError:
            return False
        except LoopError as e:  # closed session, no Claude, review dismissed
            failed.append(str(e))
            return True

    _waiting(loop, "the session to be idle")
    if not _wait(loop, ports, try_send, idle_timeout):
        if loop.stop_requested:
            return f"{not_sent}: stopped by you"
        return f"{not_sent}: the session never got idle"
    if failed:
        return f"{not_sent}: {failed[0]}"
    _waiting(loop, "the session's answer")
    if not _wait(loop, ports, lambda: ports.job(loop.key).state == "answered", answer_timeout):
        if loop.stop_requested:
            return f"{left}; stopped by you before it answered"
        return f"{left}, no answer from the session in time"
    answered = ports.job(loop.key)
    entry["answers"] = answered.answers
    entry["head_after"] = ports.head(loop.workdir)
    asks = entry["asks"] = billy_list(ports.response(answered))
    _save(loop)
    _reply(loop, ports, job, entry)
    review_record.round_answered(loop.change, entry)
    if entry["head_after"] != job.head:
        return f"{left}; the session committed while told to change nothing"
    confirmed = sum(1 for a in answered.answers if a.get("verdict") == "confirmed")
    return f"{left}: {confirmed} confirmed{', and it needs your decision (NEEDS FROM BILLY)' if asks else ''}"


def waits_for_billy(loop: Loop) -> bool:
    """It ended needing him, and he has not answered."""
    return loop.answer is None and ask(loop) is not None


def parked(loop: Loop) -> bool:
    """He stopped it, by an answer or with Stop while it ran: only he carries it on."""
    if loop.state == "running":
        return False
    if loop.answer:
        return loop.answer["answer"] == "stop"
    return loop.stop_requested or (loop.reason or "").startswith("stopped by you")


def record_answer(loop: Loop, record: dict) -> None:
    loop.answer = {**record, "round": loop.round or len(loop.rounds)}
    loop.answers.append(loop.answer)
    _save(loop)


OPEN_SHOWN = 3
OPEN_LABEL_MAX = 80
ASK_MAX = 400


def open_findings(loop: Loop) -> list[dict]:
    """The findings nobody fixed or withdrew, in order, once each, earlier rounds' disputed
    ones last."""
    left: dict[str, dict] = {}
    last = loop.rounds[-1] if loop.rounds else {}
    committed = bool(last.get("head_after")) and last["head_after"] != last.get("head")
    answers = {a["id"]: a["verdict"] for a in last.get("answers", [])}
    for f in last.get("findings", []):
        withdrawn = last.get("outcomes", {}).get(f["id"], {}).get("state") == "withdrawn"
        if not withdrawn and not (committed and answers.get(f["id"]) == "confirmed"):
            left[review.finding_label(f)] = f
    for label, severity in _disputed(loop).items():
        left.setdefault(label, {"id": None, "severity": severity, "text": label})
    return list(left.values())


def open_brief(loop: Loop) -> list[dict]:
    return [
        {"id": f.get("id"), "severity": f.get("severity"), "text": review.finding_label(f)}
        for f in open_findings(loop)
    ]


def diff_link(loop: Loop) -> str | None:
    """Lumbergh's own page with the diff of the change under review: everything the last
    review read, and what the session has committed since."""
    page = f"/session/{quote(loop.session, safe='')}?tab=git&focus=panel"
    last = loop.rounds[-1] if loop.rounds else {}
    head = last.get("head_after") or last.get("head") or loop.head
    if loop.base and head and loop.base != head:
        return f"{page}&compare={loop.base}..{head}"
    return page


def _still_open(loop: Loop) -> str:
    """What a finished loop leaves open: the session's own list for Billy, else the
    findings nobody fixed or withdrew."""
    if not loop.rounds:
        return "the latest work is not reviewed" if loop.head else "no review was finished"
    last = loop.rounds[-1]
    if last.get("asks"):
        return str(last["asks"])
    left = [review.finding_label(f) for f in open_findings(loop)]
    committed = bool(last.get("head_after")) and last["head_after"] != last.get("head")
    parts = []
    if left:
        more = len(left) - OPEN_SHOWN
        shown = "; ".join(_cap(label, OPEN_LABEL_MAX) for label in left[:OPEN_SHOWN])
        parts.append(f"{len(left)} open: {shown}" + (f"; and {more} more" if more > 0 else ""))
    elif not last.get("findings") and last.get("verdict") != "ship":
        parts.append(f"no findings could be read from the last review: {last.get('path')}")
    if committed:
        parts.append("the last commits are not reviewed")
    return "; ".join(parts) or "no open findings"


def ask(loop: Loop) -> str | None:
    """One line for Billy when a loop ended needing him: why and in which round it
    stopped, and what is still open. None while it runs, after a clean ship, and after
    his own Stop (unless a disputed finding is left)."""
    if loop.state == "running":
        return None
    reason = loop.reason or "it ended without a reason"
    why = reason.split("; ")[0]
    if reason.startswith("reviewer says ship"):
        committed = "the session committed while told to change nothing" in reason
        last = loop.rounds[-1] if loop.rounds else {}
        # Findings the session never got, or never answered: nobody has weighed them.
        unheard = last.get("findings") and "answers" not in last and not loop.stop_requested
        if not (committed or unheard or _disputed(loop) or last.get("asks")):
            return None
    elif reason.startswith("stopped by you") and not _disputed(loop):
        return None
    n = loop.round or len(loop.rounds)
    where = f" in round {n} of {loop.max_rounds}" if n else ""  # 0: it never started
    return _cap(f"review loop stopped{where}: {why}. {_still_open(loop)}", ASK_MAX)


def adopt(loop: Loop) -> None:
    """Count a loop that is on no change yet, with all it has used: one from before changes
    were counted, or one that failed before it began."""
    if loop.change:
        return
    if not loop.workdir:
        from lumbergh.routers.sessions import get_session_workdir

        loop.workdir = str(get_session_workdir(loop.session))
    with review_change.edit(loop.workdir) as change:
        loop.prior_rounds, loop.prior_cost = change.rounds, change.cost
        if loop.auto:
            loop.max_rounds, loop.cost_limit = change.rounds_ok or loop.max_rounds, change.cap
        change.rounds += len(loop.rounds)
        change.cost = round(change.cost + loop.cost, 6)
        loop.change = change.key
    _save(loop)


def open_on(change: str) -> bool:
    """A loop on it runs, waits for Billy or was stopped by him."""
    return any(
        loop.state == "running" or waits_for_billy(loop) or parked(loop)
        for loop in _of_change(change)
    )


def change_renamed(old: str, new: str) -> None:
    for loop in _of_change(old):
        loop.change = new
        _save(loop)


def change_landed(key: str) -> None:
    """The work its loops were on has shipped, which only Billy does: they ask nothing more,
    and hold up no review of what comes next."""
    for loop in _of_change(key):
        if loop.state != "running":
            at = datetime.now(tz=UTC).isoformat()
            loop.answer = {"answer": "shipped", "note": None, "by": None, "from": None, "at": at}
            _save(loop)


def _of_change(key: str) -> list[Loop]:
    try:
        keys = {p.stem for p in _dir().glob("*.json")} | set(_loops)
    except OSError:
        keys = set(_loops)
    return [loop for k in sorted(keys) if (loop := get(k)) and loop.change == key]


def fail(loop: Loop, why: str) -> None:
    """Record a loop that could not even start, so its end is seen like any other."""
    end(loop, f"the loop failed: {why}")


def end(loop: Loop, reason: str) -> None:
    """End a loop that is not running, with a reason that asks Billy."""
    loop.state, loop.reason = "done", reason
    loop.finished_at = datetime.now(tz=UTC).isoformat()
    loop.answer = None  # a go that could not be carried out is asked again
    _loops[loop.key] = loop
    _save(loop)


def _stopped_or(loop: Loop, why: str) -> str:
    return "stopped by you" if loop.stop_requested else why


# -- the real world ---------------------------------------------------------------


@review_events.harmless
def _run_of(key: str, workdir: str, reviewer: str, model: str | None) -> review_events.Run | None:
    """What the work feed is told of the review that the loop ``key`` starts now."""
    loop = get(key)
    change = review_change.of(workdir)
    passes = review.reviewers().get(reviewer, {}).get("passes", [])
    return review_events.Run(
        reviewer="loop",
        session=loop.session if loop else None,
        repo=Path(change.repo).name,
        branch=review_events.branch_name(change.branch),
        model=model or (passes[0].get("model", "sonnet") if len(passes) == 1 else None),
        round=loop.round if loop else None,
        change=change.key,
        round_cap=loop.max_rounds if loop else None,
    )


class LivePorts:
    """The ports wired to the real review job, tmux hand-back and git."""

    def __init__(
        self,
        hand_back,
        folder: str | None = None,
        reviewer: str = review.DEFAULT_REVIEWER,
        owner: str | None = None,
        goal: str | None = None,
        run_checks: bool = True,
        model: str | None = None,
    ):
        self._run_checks = run_checks
        self._model = model
        self._goal = goal
        self._hand_back = hand_back
        self._folder = folder
        self._reviewer = reviewer
        self._owner = owner

    def start_review(self, key, workdir, note, scope):
        events = review_events.expect(key, _run_of(key, workdir, self._reviewer, self._model))
        end = time.monotonic() + 600
        while True:  # another review (one at a time, server-wide) may be finishing
            try:
                return review.start(
                    key,
                    workdir,
                    self._goal,
                    None,
                    self._reviewer,
                    scope,
                    run_checks=self._run_checks,
                    folder=self._folder,
                    owner=self._owner,
                    earlier=False,
                    history=note,
                    memory=review_memory.Remembered(workdir, self._reviewer, self._model, events),
                    model=self._model,
                )
            except review.ReviewError as e:
                if "one at a time" not in str(e) or time.monotonic() > end:
                    raise
                time.sleep(POLL_SECONDS)

    def job(self, key):
        return review.get(key)

    def hand_back(self, key, session, prompt):
        self._hand_back(key, session, prompt)

    def reply(self, workdir, prompt, budget, should_stop):
        return review_reply.run(workdir, prompt, budget, should_stop)

    def reopen(self, key):
        review.mark(key, "ready")

    def response(self, job):
        try:
            return Path(job.response_path).read_text() if job.response_path else ""
        except OSError:
            return ""

    def head(self, workdir):
        return review._git(workdir, "rev-parse", "HEAD").strip()

    def sleep(self, seconds):
        time.sleep(seconds)

    def now(self):
        return time.monotonic()


def start(loop: Loop, ports: Ports, scope: review.Scope) -> Loop:
    """Begin a loop in a background thread; one per key."""
    if not loop.auto:  # the other kind has its change's, which a go can have moved
        check_limits(loop.max_rounds, loop.cost_limit)
    with review_change.edit(loop.workdir) as change:  # on disk from here, so it can be charged
        loop.change = change.key
    loop.scope = asdict(scope)
    with _guard:
        if running(loop.key):
            raise LoopError("a review loop is already running here")
        _loops[loop.key] = loop
    _begin(loop, ports, scope)
    return loop


def resume(loop: Loop, ports: Ports, scope: review.Scope) -> None:
    """Carry an ended loop on after Billy's go, with its rounds, cost and earlier findings."""
    with _guard:
        if running(loop.key):
            raise LoopError("a review loop is already running here")
        loop.state, loop.reason, loop.finished_at = "running", None, None
        loop.stop_requested, loop.answer, loop.answering = False, None, True
        loop.scope = asdict(scope)
        if loop.base and scope.kind == "since" and scope.commit:
            loop.base = scope.commit  # the branch may have been rebased while it waited
        _loops[loop.key] = loop
    _begin(loop, ports, scope)


def _begin(loop: Loop, ports: Ports, scope: review.Scope) -> None:
    threading.Thread(
        target=drive, args=(loop, ports, scope), daemon=True, name=f"review-loop-{loop.key}"
    ).start()


def reset() -> None:
    """Forget all loops (tests)."""
    _loops.clear()
