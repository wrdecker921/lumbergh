"""The reviewer's one reply to the session's answers, inside a review loop's round (QUA-332).

After the session answers a review, the findings it called wrong or unsure go to a fresh
reviewer run (reviews keep no session, so there is nothing to continue, and a fresh run
weighs the evidence without defending its own text). It gets the review and each contested
answer, can read the repo as the reviewer can, and says once per finding: withdrawn (the
evidence holds) or stands (with new evidence). A finding that stands is disputed: it goes
to Billy, with no further automatic turn that round. A finding the reply did not weigh
(skipped, failed, unparsed, contradictory) is disputed too, but the next round judges it
afresh rather than leaving it alone.

One reply per round at most. Its budget is what is left of the loop's cost limit minus a
reserve, rounded down, because --max-budget-usd stops a run only after the turn that
crosses it; a reply that ran without reporting its cost is charged its whole budget. It
takes the one-review-at-a-time lock like a review, and a Stop ends it.
"""

from __future__ import annotations

import json
import math
import re
import subprocess
import threading
import time
from typing import TYPE_CHECKING

from lumbergh import review

if TYPE_CHECKING:
    from collections.abc import Callable

REPLY_MAX_USD = 1.0  # one reply never gets a bigger budget than this
REPLY_RESERVE_USD = 0.10  # kept back from the limit: a run can overshoot its cap by a turn
REPLY_MIN_USD = 0.10  # a budget smaller than this: no reply, and the round says so
REPLY_MODEL = "sonnet"
LOCK_WAIT = 600
POLL = 1.0
WHY_MAX = 300

_LINE = re.compile(
    r"^[ \t]*(?:[-*\u2022][ \t]+)?\**(R\d+)\**(?:[ \t]*\([^)\n]*\))?[ \t]*[:.)\-\u2013\u2014][ \t]*"
    r"\**[ \t]*(withdrawn|stands)[ \t]*\**[ \t]*(?:-|:|\u2013|\u2014)[ \t]*(.+)$",
    re.IGNORECASE | re.MULTILINE,
)


def budget_for(left: float) -> float:
    """The reply's budget cap from what is left of the loop's limit, rounded down."""
    return math.floor(min(REPLY_MAX_USD, left - REPLY_RESERVE_USD) * 100) / 100


def contested(findings: list[dict], answers: list[dict]) -> list[dict]:
    """The findings the session answered wrong or unsure, with its evidence; an answer to
    an id the review does not have is left out."""
    by_id = {f.get("id"): f for f in findings}
    return [
        {
            "id": a["id"],
            "severity": by_id[a["id"]].get("severity"),
            "finding": review.finding_label(by_id[a["id"]]),
            "verdict": a["verdict"],
            "evidence": a.get("evidence", ""),
        }
        for a in answers
        if a.get("verdict") in ("wrong", "unsure") and a.get("id") in by_id
    ]


def prompt(review_text: str, items: list[dict]) -> str:
    lines = [
        f"{i['id']} ({i['severity']}): {i['finding']}\n  session says {i['verdict']} - {i['evidence']}"
        for i in items
    ]
    return (
        review.template("reply.md").strip()
        + "\n\n## Your review\n\n"
        + review_text.strip()
        + "\n\n## Contested findings\n\n"
        + "\n".join(lines)
    )


def _short(text: str) -> str:
    text = " ".join(text.split()).strip("* ")
    return text if len(text) <= WHY_MAX else text[: WHY_MAX - 1] + "…"


def parse(text: str, ids: list[str]) -> dict[str, dict]:
    """Each contested finding's outcome. withdrawn; disputed with stood=True (the reviewer
    stands by it with new evidence); or disputed with stood=False (not weighed: no line,
    or lines that contradict each other)."""
    said: dict[str, list[tuple[str, str]]] = {}
    for m in _LINE.finditer(text or ""):
        fid = m.group(1).upper()
        if fid in ids:
            said.setdefault(fid, []).append((m.group(2).lower(), _short(m.group(3))))
    out: dict[str, dict] = {}
    for fid in ids:
        lines = said.get(fid, [])
        kinds = {k for k, _ in lines}
        if not lines:
            out[fid] = {
                "state": "disputed",
                "stood": False,
                "why": "the reviewer did not answer it",
            }
        elif len(kinds) > 1:
            out[fid] = {
                "state": "disputed",
                "stood": False,
                "why": "the reviewer's reply contradicts itself",
            }
        elif kinds == {"withdrawn"}:
            out[fid] = {"state": "withdrawn", "why": lines[0][1]}
        else:
            out[fid] = {"state": "disputed", "stood": True, "why": lines[0][1]}
    return out


class ReplyFailed(review.ReviewError):
    """The reply ran but gave no usable answer; ``cost`` is what it is charged."""

    def __init__(self, why: str, cost: float | None):
        super().__init__(why)
        self.cost = cost


def _lock(should_stop: Callable[[], bool]) -> None:
    end = time.monotonic() + LOCK_WAIT
    while not review._lock.acquire(timeout=POLL):
        if should_stop():
            raise review.ReviewError("stopped before the reply started")
        if time.monotonic() > end:
            raise review.ReviewError("another review kept running; no reply this round")


def run(
    workdir: str,
    request: str,
    budget: float,
    should_stop: Callable[[], bool] = lambda: False,
) -> tuple[str, float]:
    """One fresh, read-only reviewer run with its own budget cap; (text, cost charged)."""
    _lock(should_stop)
    try:
        if should_stop():
            raise review.ReviewError("stopped before the reply started")
        cmd = review.claude_command(REPLY_MODEL, untrusted=review._in_pr_checkout(workdir))
        cmd[cmd.index("--max-budget-usd") + 1] = f"{budget:.2f}"
        try:
            p = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                errors="replace",
                cwd=workdir,
                env=review._reviewer_env(),
            )
        except OSError as e:
            raise review.ReviewError(f"could not run claude: {e}") from e
        # From here the run may have spent money: a failure is charged the whole budget.
        result: dict = {}
        t = threading.Thread(
            target=lambda: result.update(out=p.communicate(request)[0]), daemon=True
        )
        t.start()
        end = time.monotonic() + review.TIMEOUT_SECONDS
        while t.is_alive():
            t.join(POLL)
            if t.is_alive() and (should_stop() or time.monotonic() > end):
                p.kill()
                t.join(10)
                why = "stopped by you" if should_stop() else "the reply took too long"
                raise ReplyFailed(why, budget)
        try:
            out = json.loads(result.get("out") or "")
        except ValueError as e:
            raise ReplyFailed(f"claude exited {p.returncode}", budget) from e
        cost = out.get("total_cost_usd")
        charged = float(cost) if isinstance(cost, (int, float)) else budget
        if out.get("is_error") or not out.get("result"):
            raise ReplyFailed(str(out.get("result") or "no answer")[:200], charged)
        return str(out["result"]).strip(), charged
    finally:
        review._lock.release()
