"""Reviewer runs and Billy's answers, as the work feed tells them (lumbergh.work_feed).

A run is one reviewer process: of a review loop's round (``loop``), or of the review that
gates a ship (``final``, lumbergh.ship_review, which runs in a process of its own). Each is a
small file in CONFIG_DIR/reviews/runs, so the server sees the runs of other processes, and
one whose process is gone without an end is told as interrupted. The newest KEEP stay.

They say who, where, how it went and what it used, never what a review says: no findings, no
review text, no file names. Nothing here may stop a review: what can't be written is logged.
"""

from __future__ import annotations

import contextlib
import functools
import json
import logging
import os
import re
import subprocess
import time
import uuid
from collections import deque
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING, Any, ParamSpec, TypeVar

from lumbergh import review_record
from lumbergh.constants import CONFIG_DIR

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from lumbergh import review

logger = logging.getLogger(__name__)

P = ParamSpec("P")
T = TypeVar("T")

KEEP = 100
SENDER = "rev:"  # what a hand-back's `send` event is from: this and the run's id

_running: ContextVar[Run | None] = ContextVar("reviewer_run", default=None)
_live: dict[str, Run] = {}  # the run of each review job, from its start to its end
_answers: deque[dict] = deque(maxlen=KEEP)
_lock = Lock()


def harmless(tell: Callable[P, T]) -> Callable[P, T | None]:
    """Whatever goes wrong in ``tell`` is logged: an event is never worth a review, its
    verdict, or the count of its cost."""

    @functools.wraps(tell)
    def guarded(*args: P.args, **kwargs: P.kwargs) -> T | None:
        try:
            return tell(*args, **kwargs)
        except Exception:
            logger.warning("the work feed is not told of a reviewer run", exc_info=True)
            return None

    return guarded


def _dir() -> Path:
    return CONFIG_DIR / "reviews" / "runs"


def _write(record: dict) -> None:
    try:
        path = _dir() / f"{record['run_id']}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(record))
        tmp.replace(path)
    except OSError:
        logger.warning("could not save a reviewer run", exc_info=True)


def _read(path: Path) -> dict | None:
    try:
        record = json.loads(path.read_text())
        return record if record["run_id"] == path.stem and record["start"] else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _born(pid: int) -> str | None:
    """When the process started, to tell it from a later one with its number. None: it is
    gone. "" where the system does not say."""
    try:
        return Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[19]
    except (OSError, IndexError):
        if Path("/proc/self/stat").exists():
            return None
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return None
    except OSError:
        pass
    return ""


@dataclass
class Run:
    """One reviewer's run, from before it starts; a second try gets an id of its own."""

    reviewer: str  # loop | final
    session: str | None
    repo: str | None
    branch: str | None
    model: str | None
    round: int | None
    change: str | None = None  # review_change.Change.key
    round_cap: int | None = None
    repo_dir: str | None = None  # a final review's: what its record is found by (review_record)
    record: dict | None = None
    state: str = "failed"
    began: float = 0.0
    took: float = 0.0
    tokens_in: int | None = None
    tokens_out: int | None = None
    head: str | None = None  # the commit reviewed, once known
    findings: list[dict] | None = None  # severities, for the change's record (review_record)

    @property
    def run_id(self) -> str | None:
        return self.record["run_id"] if self.record else None

    @contextlib.contextmanager
    def going(self, resumed: bool) -> Iterator[None]:
        """Around the reviewer process: the start is told now, the end once finish() has
        what it cost."""
        from lumbergh.review import NoTalkError

        self._begin(resumed)
        token = _running.set(self)
        try:
            yield
            self.state = "done"
        except BaseException as e:
            late = (e, e.__cause__)
            if not isinstance(e, Exception):  # stopped by a signal
                self.state = "interrupted"
            elif any(isinstance(x, subprocess.TimeoutExpired) for x in late):
                self.state = "timeout"
            self.took = time.monotonic() - self.began
            if isinstance(e, NoTalkError):  # there is another try, which is another run
                self.finish(None)
            raise
        finally:
            self.took = time.monotonic() - self.began
            _running.reset(token)

    @harmless
    def _begin(self, resumed: bool) -> None:
        self.state, self.began = "failed", time.monotonic()
        self.tokens_in = self.tokens_out = None
        self.findings = None
        run_id = uuid.uuid4().hex[:12]
        self.record = {
            "run_id": run_id,
            "start": {
                "run_id": run_id,
                "session": self.session,
                "repo": self.repo,
                "branch": self.branch,
                "reviewer": self.reviewer,
                "model": self.model,
                "round": self.round,
                "resumed": resumed,
            },
            "end": None,
            "at": time.time(),
            "pid": os.getpid(),
            "born": _born(os.getpid()),
            "change": self.change,
            "round_cap": self.round_cap,
        }
        _write(self.record)
        _prune()
        review_record.started(
            self.change, self.record["start"], self.record["at"], self.repo_dir, self.head
        )

    @harmless
    def finish(
        self,
        cost: float | None,
        verdict: str | None = None,
        must_fix: int | None = None,
        nits: int | None = None,
        failed: bool = False,
    ) -> None:
        """Tell the end, once; nothing when the reviewer never started. ``failed``: it ran,
        but no review came of it."""
        if not self.record or self.record["end"]:
            return
        state = "failed" if failed and self.state == "done" else self.state
        done = state == "done"
        end = {
            "run_id": self.run_id,
            "state": state,
            "verdict": verdict if done else None,
            "must_fix": must_fix if done else None,
            "nits": nits if done else None,
            "cost_usd": round(cost, 6) if cost is not None else None,
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
            "duration_s": round(self.took, 1),
        }
        # On the change's record first: its totals then count this review too.
        review_record.ended(self.change, end, self.head, self.findings)
        self.record["end"] = {**end, **_change_totals(self.record)}
        _write(self.record)

    @harmless
    def finish_loop(self, job: review.Job) -> None:
        """The end of a loop's round, from its review job."""
        from lumbergh.review import summarize

        clean = not job.findings and summarize(job.review or "")["verdict"] == "ship"
        nits = sum(1 for f in job.findings if f.get("severity") == "nit")
        self.head = job.head
        self.findings = [
            {"id": f.get("id"), "severity": f.get("severity"), "outcome": None, "commit": None}
            for f in job.findings
        ]
        self.finish(
            job.cost_usd,
            "CLEAN" if clean else "FINDINGS",
            len(job.findings) - nits,
            nits,
            failed=job.state != "ready",
        )

    @harmless
    def finish_final(self, cost: float | None, verdict: str, text: str) -> None:
        """The end of a ship's review, from its reply."""
        found = labels(text)
        self.findings = review_record.final_findings(found)
        self.finish(cost, verdict, found.count("M"), found.count("N"))


def _change_totals(record: dict) -> dict:
    """What the change has used, this run included. The cost is its review record's
    (review_record), which counts every kind of review, final ones too, and the replies, or
    the loops' budget (review_change) where that is more: a change under way before its
    record began. The rounds are
    the budget's loop rounds (since the last pivot, as round_cap counts them); for a change
    with no loop budget, the loop rounds on its record."""
    from lumbergh import review_change

    change = kept = None
    if record.get("change"):
        try:
            kept = review_record.current(record["change"], record["run_id"])
        except Exception:
            logger.warning("could not read the review record of a change", exc_info=True)
        try:  # under its new name, when its branch was renamed while the review ran
            key = kept["key"] if kept else record["change"]
            change = review_change.load(key) or review_change.load(record["change"])
        except Exception:  # a record that can't be read: the run is told without it
            logger.warning("could not read the totals of a change", exc_info=True)
    totals = review_record.totals(kept) if kept else {}
    known = [c for c in (totals.get("cost_usd"), change.cost if change else None) if c is not None]
    # The larger: a change under way before its record began has cost the record never saw.
    cost = max(known) if known else None
    rounds = change.rounds if change else (totals.get("loop_reviews", 0) if kept else None)
    return {"change_cost_usd": cost, "change_rounds": rounds, "round_cap": record.get("round_cap")}


def _prune() -> None:
    """Keep the newest KEEP, and every one with no end yet."""
    with contextlib.suppress(OSError):
        by_age = sorted(_dir().glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        for path in by_age[KEEP:]:
            record = _read(path)
            if record is None or record["end"]:
                path.unlink(missing_ok=True)


@harmless
def count_tokens(out: Any) -> None:
    """Add what ``claude -p --output-format json`` says one process used, to the run it is of
    (none for a reviewer that is in no run: a single review, a reply). Input counts what was
    read from and written to the cache too."""
    run = _running.get()
    usage = out.get("usage") if isinstance(out, dict) else None
    if run is None or not isinstance(usage, dict):
        return

    def total(*names: str) -> int:
        return sum(v for n in names if isinstance(v := usage.get(n), int))

    run.tokens_in = (run.tokens_in or 0) + total(
        "input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"
    )
    run.tokens_out = (run.tokens_out or 0) + total("output_tokens")


def expect(key: str, run: Run | None) -> Run | None:
    """``run`` is the one the review job ``key`` is about to start."""
    _live.pop(key, None)
    if run:
        _live[key] = run
    return run


def take(key: str) -> Run | None:
    return _live.pop(key, None)


def runs() -> dict[str, dict]:
    """Every run kept, by id: {"start": ..., "end": ... or None}, oldest first."""
    found = []
    for path in _dir().glob("*.json"):
        record = _read(path)
        if record and not record["end"] and _gone(record):
            record = _read(path)  # it may have told its end just before it went
            if record and not record["end"]:
                review_record.ended(record.get("change"), _cut_off(record, totals=False))
                record["end"] = _cut_off(record)
                _write(record)
        if record:
            found.append(record)
    found.sort(key=lambda r: r.get("at") or 0)
    return {r["run_id"]: {"start": r["start"], "end": r["end"]} for r in found}


def _gone(record: dict) -> bool:
    return _born(int(record.get("pid") or 0)) != record.get("born")


def _cut_off(record: dict, totals: bool = True) -> dict:
    """The end of a run whose process went away: a server restart, a kill."""
    nothing = ("verdict", "must_fix", "nits", "cost_usd", "tokens_in", "tokens_out", "duration_s")
    return {
        "run_id": record["run_id"],
        "state": "interrupted",
        **dict.fromkeys(nothing),
        **(_change_totals(record) if totals else {}),
    }


def answered(
    session: str,
    branch: str | None,
    answer: str,
    change: str | None = None,
    waited_s: float | None = None,
) -> None:
    """Billy answered a review loop. In memory: whoever listens hears it within seconds; and
    on the change's record (review_record), with how long the loop had waited for him."""
    at = round(time.time(), 3)
    with _lock:
        _answers.append(
            {
                "id": uuid.uuid4().hex[:12],
                "session": session,
                "branch": branch_name(branch),
                "answer": answer,
                "at": at,
            }
        )
    review_record.answered(change, answer, at, waited_s)


def answers() -> dict[str, dict]:
    with _lock:
        return {a["id"]: {k: v for k, v in a.items() if k != "id"} for a in _answers}


def branch_name(branch: str | None) -> str | None:
    """None for work on no branch: a change's name for that holds a folder."""
    from lumbergh import review_change

    return None if not branch or branch.startswith(review_change.DETACHED) else branch


_LABEL = re.compile(r"\b(MUST[ -]FIX|NIT)[Ss]?\b")
_ITEM = re.compile(r"(?:\*\*)?\d+[.)]|[-*] |#|\*\*|MUST[ -]FIX|NIT")


def count_labels(text: str) -> tuple[int, int]:
    """(must-fix, nits) in a final reviewer's reply."""
    found = labels(text)
    return found.count("M"), found.count("N")


def labels(text: str) -> list[str]:
    """Each finding of a final reviewer's reply in order, "M" (must fix) or "N" (nit): each
    item that carries the label, or that stands under a heading which is only the label."""
    found: list[str] = []
    under = None
    for line in text.splitlines():
        if not _ITEM.match(line):
            continue  # prose, or the details of an item
        label = _LABEL.search(line)
        if label:
            rest = _LABEL.sub("", line, count=1).strip(" #*:_")
            under = None if rest else label[1][0]
            if rest:
                found.append(label[1][0])
        elif line.startswith("#") or re.match(r"\*\*(?!\d)", line):
            under = None  # another heading
        elif under:
            found.append(under)
    return found


def reset() -> None:
    """Forget what is in memory (tests)."""
    _live.clear()
    with _lock:
        _answers.clear()
