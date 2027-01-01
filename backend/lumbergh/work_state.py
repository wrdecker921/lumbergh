"""Where each piece of work stands: one record per work item, worked out from facts.

A work item is one worktree session doing one change. It sits in exactly one stage (a
board column) and can carry two flags that cut across stages: needs_you and problem.
Coordinators, researchers and journals are not items; they get a slim "strip" entry
saying what each is on.

The stage is either said (``lb stage``: stored with the session, see said_stage) or
worked out from what Lumbergh already tracks: the session's idle/hook state, its review
job and review loop, a ship receipt for its tip, and whether prod contains the tip. A
said stage wins while it is fresh: newer than the evidence behind the derived one, and
under SAID_MAX_AGE old. Shipped always wins, because nothing comes after it. Blocked and
error never move a card; they raise its flags (needs you, problem) instead.

Everything here is a pure function of a facts dict, so a table of fact combinations
pins it down (test_work_state.py). Gathering the facts is work_feed's job.

Facts, per session (every key optional unless noted):
    name (required), kind, type, workdir, repo, branch, parent
    alive: bool                     the tmux session exists
    state: working|idle|blocked|error|unknown
    state_since: epoch              when it entered that state
    activity_at: epoch              last hook event or pane change
    said: {stage, note, needs_you, attach, at}
    job: {state, verdict, started_at, finished_at, error, findings}   (review.Job)
    loop: {state, reason, rounds, waiting, started_at, finished_at,
           ask, answer, open, review, diff}   (review_loop.Loop; ask: its line for Billy,
           review_loop.ask; answer: his recorded answer, the only thing that clears it)
    receipt: SHIP|HOLD              ship receipt for the tip's tree
    shipped: bool, shipped_at       prod contains the tip, and the branch has commits
    in_line: bool                   waits for a review loop to start (review_auto)
    pr_waiting: bool                a merged PR of this tip waits for "ship"
    has_brief: bool, delivered: bool
    needs_answer: str               the question detector's reason (not used for flags)
    last_reply: str
"""

from __future__ import annotations

import re

STAGES = ("next", "building", "queued", "review", "fixing", "ready", "shipped")
SAID_STAGES = frozenset(STAGES)
STRIP_KINDS = frozenset({"coordinator", "research", "journal"})

# A said stage older than this gives way to whatever the facts say.
SAID_MAX_AGE = 24 * 3600
# Working with no hook event and no pane change for this long, while building or fixing.
QUIET_PROBLEM_SECS = 20 * 60
NEVER = float("inf")
BLURB_MAX = 140

# Same rules as the frontend's sessionKind.ts KIND_RULES, first match wins, tested
# against the session name and its workdir's basename. Anything else is code.
_KIND_RULES: tuple[tuple[str, object], ...] = (
    ("coordinator", lambda t: t in ("bill", "remote-control") or "coordinator" in t),
    ("journal", lambda t: "journal" in t or "second-brain" in t),
    ("research", lambda t: "research" in t or t.startswith("explore")),
    ("upkeep", lambda t: "friction" in t),
)
_KINDS = frozenset({"coordinator", "code", "research", "journal", "upkeep"})

_TICKET = re.compile(r"(?<![A-Za-z0-9])([A-Za-z]{2,6})-(\d{1,6})(?![0-9])")

# Loop endings that mean the reviewer never got to say anything useful.
_LOOP_FAILED = ("the review failed", "the review did not finish in time", "the loop failed")


def kind_of(name: str, workdir: str | None = None, stored: str | None = None) -> str:
    if stored in _KINDS:
        return stored
    base = (workdir or "").rstrip("/").rsplit("/", 1)[-1]
    texts = [t.lower() for t in (name, base) if t]
    for kind, test in _KIND_RULES:
        if any(test(t) for t in texts):  # type: ignore[operator]
            return kind
    return "code"


def ticket_of(*texts: str | None) -> str | None:
    """The first TICKET-123 in the branch or name, upper-cased (tp-41 -> TP-41)."""
    for text in texts:
        if not text:
            continue
        m = _TICKET.search(text)
        if m:
            return f"{m.group(1).upper()}-{m.group(2)}"
    return None


def role_of(facts: dict) -> str:
    """'item' (a card on the board), 'strip' (the line above it), or 'none'."""
    kind = facts.get("kind") or kind_of(facts["name"], facts.get("workdir"))
    if kind in STRIP_KINDS:
        return "strip"
    if kind == "code" and (facts.get("type") == "worktree" or facts.get("branch")):
        return "item"
    return "none"


def blurb_of(facts: dict, now: float) -> str:
    said = _fresh_said(facts, now)
    if said and said.get("note"):
        return _first_line(said["note"])
    return _first_line(facts.get("last_reply") or "")


def _first_line(text: str) -> str:
    line = text.strip().splitlines()[0].strip() if text.strip() else ""
    # last_reply is already one line; take its first sentence when that is short enough.
    m = re.match(r"(.+?[.!?])(\s|$)", line)
    if m and len(m.group(1)) >= 20:
        line = m.group(1)
    if len(line) > BLURB_MAX:
        cut = line[: BLURB_MAX - 1]
        space = cut.rfind(" ")
        line = (cut[:space] if space > BLURB_MAX // 2 else cut).rstrip(" ,;:-") + "…"
    return line


def _fresh_said(facts: dict, now: float) -> dict | None:
    said = facts.get("said")
    if not said or said.get("stage") not in SAID_STAGES:
        return None
    if now - float(said.get("at") or 0) > SAID_MAX_AGE:
        return None
    return said


def _working_since(facts: dict, t: float | None) -> bool:
    """The session is working, and started after ``t``: it has moved on from whatever
    happened at ``t`` (an answer came, it picked the work back up)."""
    if t is None or facts.get("state") != "working":
        return False
    return float(facts.get("state_since") or 0) > t


def _same_tip(facts: dict, reviewed: str | None) -> bool:
    """A ship verdict is for the tip it reviewed: a commit since then is unreviewed work.
    Unknown on either side (an old record, no git) counts as the same."""
    head = facts.get("head")
    return not (head and reviewed) or head == reviewed


def answered(facts: dict, at: float | None) -> bool:
    """Evidence that someone answered what the session asked with --needs-you at ``at`` (a
    review loop takes only a recorded answer, lumbergh.review_answer): a prompt after the
    asking turn ended (hooks), or input sent from Lumbergh after it (sessions without
    hooks). The screen's guess is not evidence: a restarted idle monitor calls every
    pane working for its first seconds. A said --needs-you comes from a tool call
    inside the asking turn, so for it the turn must have ended first (said_stage stamps
    turn_ended_at on the Stop after it)."""
    if at is None:
        return False
    ended = (facts.get("said") or {}).get("turn_ended_at")
    asked_end = float(ended) if ended else None
    prompt = facts.get("prompt_at")
    if prompt is not None and asked_end is not None and float(prompt) > asked_end:
        return True
    typed = facts.get("input_at")
    if typed is None or float(typed) <= float(at):
        return False
    # Input with no hooks at all, or after the asking turn ended.
    return prompt is None or (asked_end is not None and float(typed) > asked_end)


def _loop_asks(loop: dict) -> bool:
    if loop.get("ask"):
        return True
    if loop.get("state") != "done":
        return False
    reason = str(loop.get("reason") or "")
    return "NEEDS FROM BILLY" in reason or re.search(r"\bneeds? you\b", reason) is not None


# What a running loop waits on while the reviewer has the work (review_loop._waiting):
# its fresh review, or its reply to the session's answers. Anything else waits on the
# session, which is fixing.
_REVIEWER_WAITS = frozenset({"the review", "the reviewer's reply"})


def _loop_stage(facts: dict, loop: dict, job: dict | None) -> tuple[str, float | None, str] | None:
    if loop.get("state") == "running":
        if loop.get("waiting") in _REVIEWER_WAITS or (job and job.get("state") == "running"):
            return "review", (job or {}).get("started_at") or loop.get("started_at"), "loop: review"
        return "fixing", (job or {}).get("finished_at") or loop.get("started_at"), "loop: fixing"
    shipped_it = loop.get("state") == "done" and str(loop.get("reason") or "").startswith(
        "reviewer says ship"
    )
    fresh = not _working_since(facts, loop.get("finished_at")) and _same_tip(
        facts, loop.get("head")
    )
    if shipped_it and fresh:
        return "ready", loop.get("finished_at"), "loop: reviewer says ship"
    return None


def _job_stage(facts: dict, job: dict) -> tuple[str, float | None, str] | None:
    state, done = job.get("state"), job.get("finished_at")
    if state == "sent":
        return "fixing", done, "review handed back"
    if state in ("ready", "answered") and _working_since(facts, done):
        return "fixing", done, "working after the review"
    if (
        state in ("ready", "answered")
        and job.get("verdict") == "ship"
        and _same_tip(facts, job.get("head"))
    ):
        return "ready", done, "reviewer says ship"
    if state == "ready" and _same_tip(facts, job.get("head")):
        return "review", done, "review results in"
    return None


def _derived_stage(facts: dict) -> tuple[str, float | None, str]:
    """(stage, when the evidence for it happened or None, why)."""
    if facts.get("shipped"):
        return "shipped", facts.get("shipped_at"), "prod contains the tip"
    job = facts.get("job") or None
    if job and job.get("state") == "dismissed":
        job = None
    loop = facts.get("loop") or None
    if loop and job and float(job.get("started_at") or 0) > float(loop.get("finished_at") or NEVER):
        loop = None  # a review after the loop ended says more than the loop does
    found = _loop_stage(facts, loop, job) if loop and loop.get("state") == "running" else None
    if found is None and job and job.get("state") == "running":
        found = ("review", job.get("started_at"), "review running")
    if found is None and loop:
        found = _loop_stage(facts, loop, job)
    if found is None and facts.get("receipt") == "SHIP":
        found = ("ready", facts.get("receipt_at"), "ship receipt")
    if found is None and job:
        found = _job_stage(facts, job)
    if found is not None:
        return found
    if facts.get("has_brief") and not facts.get("delivered"):
        return "next", None, "brief not started"
    return "building", None, "default"


def _queue_spent(facts: dict, said: dict) -> bool:
    """A said `queued` asked for a review; a loop that runs now, or ended since, was it.
    Without this a loop that ends short of a ship leaves its card waiting for a review. One
    that was refused (said_stage.refuse_queued) waits for nothing either."""
    if said["stage"] != "queued":
        return False
    if said.get("refused") and not facts.get("in_line"):
        return True
    loop = facts.get("loop")
    if not loop:
        return False
    if loop.get("state") == "running":
        return True
    return not facts.get("in_line") and float(loop.get("finished_at") or 0) > float(
        said.get("at") or 0
    )


def _said_after_loop(facts: dict, said: dict | None) -> float:
    """When a stage was said that counts as moving on from an ended loop, or 0. Saying
    `queued` is what a session does at the end of any turn, the one a limit or a Stop cut
    into included: it counts only when a new loop comes of it (in_line)."""
    if not said or (said["stage"] == "queued" and not facts.get("in_line")):
        return 0.0
    return float(said.get("at") or 0)


def _needs_you(facts: dict, said: dict | None) -> tuple[str | None, dict]:
    """(why, what goes with it: the files of a said ask, a loop's open findings and diff).

    A loop that waits for Billy shows first, over a prompt on the screen too: it is the one
    that takes a recorded answer. Only that answer, or the change having shipped, clears it."""
    loop = facts.get("loop") or {}
    if _loop_asks(loop) and not loop.get("answer") and not facts.get("shipped"):
        with_it = {
            "answers": ["go", "stop", "pivot"],
            "findings": loop.get("open") or [],
            "review": loop.get("review"),
            "diff": loop.get("diff"),
        }
        return loop.get("ask") or f"review loop: {loop.get('reason')}", with_it
    if facts.get("state") == "blocked":
        return facts.get("needs_answer") or "waiting at a prompt", {}
    if said and said.get("needs_you") and not answered(facts, said.get("at")):
        attach = list(said.get("attach") or [])
        return str(said["needs_you"]), {"attach": attach} if attach else {}
    if facts.get("pr_waiting"):
        return 'merged PR waiting for "ship"', {}
    return None, {}


def _problem(facts: dict, stage: str, said: dict | None, now: float) -> str | None:
    if facts.get("alive") is False:
        return "session not running"
    if facts.get("state") == "error":
        return "agent error"
    said_at = float(said.get("at") or 0) if said else 0.0
    job = facts.get("job") or {}
    if job.get("state") == "error" and float(job.get("finished_at") or 0) >= said_at:
        return f"review failed: {job.get('error') or 'no reason given'}"
    loop = facts.get("loop") or {}
    reason = str(loop.get("reason") or "")
    loop_end = float(loop.get("finished_at") or 0)
    newer_job = float(job.get("started_at") or 0) > loop_end
    if loop and loop_end >= _said_after_loop(facts, said) and not newer_job:
        partly = re.search(r"\d+ files? not fully reviewed \(too big\)", reason)
        if loop.get("state") == "done" and partly:
            return f"partly reviewed: {partly.group(0)}"
        if loop.get("state") == "interrupted":
            return f"review loop interrupted: {reason or 'no reason given'}"
        if loop.get("state") == "done" and reason.startswith(_LOOP_FAILED):
            return f"review loop: {reason}"
    last = facts.get("activity_at")
    says_working = stage in ("building", "fixing") and facts.get("state") == "working"
    if says_working and last is not None and now - float(last) >= QUIET_PROBLEM_SECS:
        return f"no activity for {int((now - float(last)) // 60)} min"
    return None


def derive(facts: dict, now: float) -> dict:
    """The work-item record for one worktree session's facts."""
    name = facts["name"]
    derived, evidence_at, why = _derived_stage(facts)
    said = _fresh_said(facts, now)
    stage, by, stage_at = derived, "derived", evidence_at
    said_wins = said and derived != "shipped" and not _queue_spent(facts, said)
    if said and said_wins and float(said.get("at") or 0) >= float(evidence_at or 0):
        stage, by, stage_at, why = said["stage"], "said", float(said["at"]), "said"
    needs, with_it = _needs_you(facts, said)
    problem = _problem(facts, stage, said, now)
    loop = facts.get("loop") or {}
    job = facts.get("job") or {}
    rounds = int(loop.get("rounds") or 0) if loop else (1 if job and job.get("state") else 0)
    return {
        "item": name,
        "name": name,
        "kind": facts.get("kind") or "code",
        "repo": facts.get("repo"),
        "branch": facts.get("branch"),
        "ticket": ticket_of(facts.get("branch"), name),
        "state": facts.get("state") or "unknown",
        "stage": stage,
        "by": by,
        "why": why,
        "stage_at": stage_at,
        "note": (said or {}).get("note") if by == "said" else None,
        "needs_you": {
            "on": needs is not None,
            "why": needs,
            **with_it,
        },
        "problem": {"on": problem is not None, "why": problem},
        "blurb": blurb_of(facts, now),
        "rounds": rounds,
    }


def strip_entry(facts: dict, now: float) -> dict:
    return {
        "name": facts["name"],
        "kind": facts.get("kind") or kind_of(facts["name"], facts.get("workdir")),
        "repo": facts.get("repo"),
        "state": facts.get("state") or "unknown",
        "blurb": blurb_of(facts, now),
    }
