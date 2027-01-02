"""One durable record per change (a branch of a repo), from its first review to its ship.

review_change keeps what a change may still spend, and starts its totals again once it lands.
This keeps what happened, for good: every review of it (a loop's rounds, the final review that
gates a ship, the neon rounds a session says it ran), what each found and what became of each
finding, Billy's answers and how long each waited, and the ship. One file per change in
CONFIG_DIR/reviews/changes/records: ``<key>.json`` while the change is open, and
``<key>-<closed>.json`` once it shipped, landed another way or its branch was deleted. Closed
files are never rewritten, but for one: a change closed as landed by the restart of the ship
that landed it is then marked shipped.

Written by the paths that tell the work feed (review_events: a run's start and end, Billy's
answer), so a record can't disagree with the feed; the final review runs in a process of its
own, so each write takes a file lock. Nothing here may stop a review or a ship: what can't be
written is logged.

What a record holds is counts, times, ids, commits and names of branches, never what a review
or an answer says and never a file name, as the feed (lumbergh.work_scrub). An open one that
has had a final or neon review also keeps its repo's folder and the change's last own commit,
which sweep() needs to see that it landed or that its branch is gone; they go when it closes.

CLI: ``python -m lumbergh.review_record ship --repo DIR --from SHA --to SHA --tag TAG
[--branch REF]``, which local/lb-ship runs once a ship has landed; it prints the one-line
summary that goes into the ship log.
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import functools
import json
import logging
import os
import re
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, ParamSpec, TypeVar

from lumbergh.constants import CONFIG_DIR

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator

    from lumbergh import review_change

logger = logging.getLogger(__name__)

P = ParamSpec("P")
T = TypeVar("T")

VERSION = 1
KINDS = ("loop", "final", "neon", "single")
OUTCOMES = ("fixed", "rejected", "deferred")
_TICKET = re.compile(r"(?i)\bqua-(\d+)\b")
_SHA = re.compile(r"\b[0-9a-f]{7,40}\b")
GIT_TIMEOUT = 30
_WHILE_OPEN = ("repo_dir", "tip")  # where an open record's change is, for sweep()


def harmless(write: Callable[P, T]) -> Callable[P, T | None]:
    @functools.wraps(write)
    def guarded(*args: P.args, **kwargs: P.kwargs) -> T | None:
        try:
            return write(*args, **kwargs)
        except Exception:
            logger.warning("the review record of a change was not written", exc_info=True)
            return None

    return guarded


def records_dir() -> Path:
    return CONFIG_DIR / "reviews" / "changes" / "records"


def iso(at: float | None) -> str | None:
    if at is None:
        return None
    return datetime.fromtimestamp(at, tz=UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def epoch(at: str | None) -> float | None:
    if not at:
        return None
    try:
        return datetime.fromisoformat(at).timestamp()
    except ValueError:
        return None


def ticket_of(branch: str | None) -> str | None:
    m = _TICKET.search(branch or "")
    return f"QUA-{m.group(1)}" if m else None


def new(key: str, repo: str | None, branch: str | None) -> dict:
    return {
        "v": VERSION,
        "key": key,
        "repo": repo,
        "branch": branch,
        "session": None,  # kept only where there is no branch to name it by (backfill)
        "ticket": ticket_of(branch),
        "first_commit_at": None,
        "ready_at": None,  # the first review asked for
        "shipped_at": None,
        "ship_tag": None,
        "closed": None,  # shipped | landed | deleted
        "closed_at": None,
        "files": None,
        "lines_added": None,
        "lines_removed": None,
        "fix_commits": None,  # commits made after the first review was asked for
        "reviews": [],
        "answers": [],
        "backfilled": False,
        "totals": {},
    }


def new_review(kind: str, **known: Any) -> dict:
    review: dict[str, Any] = {
        "run_id": None,
        "kind": kind,
        "model": None,
        "round": None,
        "started_at": None,
        "ended_at": None,
        "duration_s": None,
        "state": None,
        "verdict": None,
        "must_fix": None,
        "nits": None,
        "cost_usd": None,
        "tokens_in": None,
        "tokens_out": None,
        "head": None,
        "findings": [],
    }
    review.update(known)
    return review


def totals(record: dict) -> dict:
    reviews = record.get("reviews") or []
    costs = [r["cost_usd"] for r in reviews if r.get("cost_usd") is not None]
    replies = [r["reply_cost_usd"] for r in reviews if r.get("reply_cost_usd") is not None]
    ready, shipped = epoch(record.get("ready_at")), epoch(record.get("shipped_at"))
    waits = [a["waited_s"] for a in record.get("answers") or [] if a.get("waited_s") is not None]
    by_kind = {k: sum(1 for r in reviews if r.get("kind") == k) for k in KINDS}
    return {
        "reviews": len(reviews),
        **{f"{k}_reviews": n for k, n in by_kind.items() if n},
        # what the reviewers' replies to disputed findings cost is in it too
        "cost_usd": round(sum(costs) + sum(replies), 6) if costs or replies else None,
        "cost_known": len(costs),
        "must_fix": _sum(r.get("must_fix") for r in reviews),
        "nits": _sum(r.get("nits") for r in reviews),
        "ready_to_ship_s": round(shipped - ready, 1) if ready and shipped else None,
        "waited_on_billy_s": round(sum(waits), 1) if waits else None,
        "fix_commits": record.get("fix_commits"),
    }


def _sum(values: Iterable[int | None]) -> int | None:
    known = [v for v in values if v is not None]
    return sum(known) if known else None


# -- the files ---------------------------------------------------------------------


@contextlib.contextmanager
def _locked() -> Iterator[None]:
    """One writer at a time, across the server and a final review's own process."""
    d = records_dir()
    d.mkdir(parents=True, exist_ok=True)
    with (d / ".lock").open("a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        yield


def _open_path(key: str) -> Path:
    return records_dir() / f"{key}.json"


def _read(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("key") else None


def _write(path: Path, record: dict, exclusive: bool = False) -> None:
    record["totals"] = totals(record)
    text = json.dumps(record, indent=1)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(text)
    if exclusive:  # never over a record that is there, and never seen half written
        try:
            os.link(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
        return
    tmp.replace(path)


def _close(record: dict, how: str, at: float | None = None, was_open: bool = True) -> None:
    """Move the open record to its closed name, where nothing writes it again. ``was_open``
    False: a new record, never at the open name, so whatever is there stays."""
    record["closed"], record["closed_at"] = how, iso(at or time.time())
    for k in _WHILE_OPEN:
        record.pop(k, None)
    stamp = int(epoch(record["closed_at"]) or time.time())
    path = records_dir() / f"{record['key']}-{stamp}.json"
    n = 1
    while path.exists():
        n += 1
        path = records_dir() / f"{record['key']}-{stamp}-{n}.json"
    _write(path, record, exclusive=True)
    if was_open:
        _open_path(record["key"]).unlink(missing_ok=True)


@contextlib.contextmanager
def _edit(
    key: str,
    repo: str | None = None,
    branch: str | None = None,
    create: bool = True,
    run_id: str | None = None,
) -> Iterator[dict | None]:
    """``run_id``: the record that run is on, wherever a rename carried it (_holder)."""
    with _locked():
        key = _holder(key, run_id)
        path = _open_path(key)
        record = _read(path)
        if record is None and create:
            record = new(key, repo, branch)
        yield record
        if record is not None:
            _write(path, record)


def current(key: str | None, run_id: str | None = None) -> dict | None:
    """The open record of the change ``key``, as it stands (no lock: writes replace it whole);
    with ``run_id``, the one that run is on by now (_holder)."""
    return _read(_open_path(_holder(key, run_id))) if key else None


def every(extra: Iterable[Path] = ()) -> list[dict]:
    """Every record kept, open and closed, oldest first, then those in ``extra`` files
    (one record per line, as backfill writes them)."""
    found: list[dict] = []
    d = records_dir()
    if d.is_dir():
        found.extend(r for path in sorted(d.glob("*.json")) if (r := _read(path)))
    for path in extra:
        for line in path.read_text().splitlines():
            with contextlib.suppress(ValueError):
                if isinstance(data := json.loads(line), dict) and data.get("key"):
                    found.append(data)
    found.sort(key=lambda r: r.get("ready_at") or r.get("shipped_at") or "")
    for r in found:
        r.pop("repo_dir", None)  # a folder of this machine, for sweep() alone
    return found


# -- what the review paths tell ----------------------------------------------------


def _find(record: dict, run_id: str | None) -> dict | None:
    if not run_id:
        return None
    return next((r for r in record["reviews"] if r.get("run_id") == run_id), None)


@harmless
def started(
    key: str | None,
    start: dict,
    at: float,
    repo_dir: str | None = None,
    head: str | None = None,
) -> None:
    """A reviewer run began (review_events.Run): the first one is when the change was ready.
    ``repo_dir`` and ``head``: for a final review, which no loop budget (review_change) keeps
    track of, where the change is and the commit it is at."""
    if not key:
        return
    where = {}
    if repo_dir:
        carried(repo_dir, start.get("branch"))
        where = _where(repo_dir, start.get("branch"), head)
    with _edit(key, start.get("repo"), start.get("branch")) as record:
        assert record is not None
        record["repo"] = start.get("repo") or record["repo"]
        if start.get("branch"):
            record["branch"] = start["branch"]
            record["ticket"] = record["ticket"] or ticket_of(start["branch"])
        record["ready_at"] = record["ready_at"] or iso(at)
        record.update(where)
        if _find(record, start.get("run_id")):
            return
        record["reviews"].append(
            new_review(
                start.get("reviewer") or "loop",
                run_id=start.get("run_id"),
                model=start.get("model"),
                round=start.get("round"),
                started_at=iso(at),
            )
        )


def _holder(key: str, run_id: str | None) -> str:
    """The open record a run is on: ``key``'s, or, when the branch was renamed while it ran,
    the one that was carried on to."""
    if not run_id or _find(current(key) or {"reviews": []}, run_id):
        return key
    return next((r["key"] for r in _open() if _find(r, run_id)), key)


_ENDED = ("state", "verdict", "must_fix", "nits", "cost_usd", "tokens_in", "tokens_out")


@harmless
def ended(
    key: str | None, end: dict, head: str | None = None, findings: list[dict] | None = None
) -> None:
    """A reviewer run ended (review_events.Run.finish), or was found cut off."""
    if not key:
        return
    with _edit(key, create=False, run_id=end.get("run_id")) as record:
        review = _find(record, end.get("run_id")) if record else None
        if review is None:
            return
        review.update({k: end.get(k) for k in _ENDED})
        review["duration_s"] = end.get("duration_s")
        review["ended_at"] = iso(time.time())
        review["head"] = head or review.get("head")
        if findings is not None:
            review["findings"] = findings


def loop_findings(entry: dict) -> list[dict]:
    """What became of each finding of a loop's round (review_loop), from the session's answers
    and the reviewer's reply: confirmed and committed is fixed, with the commit its answer
    names if it names one; wrong, or withdrawn by the reviewer, is rejected; unsure, or
    confirmed with nothing committed, is deferred. None while unanswered."""
    answers = {a.get("id"): a for a in entry.get("answers") or []}
    outcomes = entry.get("outcomes") or {}
    after = entry.get("head_after")
    committed = bool(after) and after != entry.get("head")
    found = []
    for f in entry.get("findings") or []:
        said = answers.get(f.get("id"))
        verdict = said.get("verdict") if said else None
        outcome, commit = None, None
        if verdict == "confirmed":
            outcome = "fixed" if committed else "deferred"
        elif verdict == "wrong":
            outcome = "rejected"
        elif verdict:
            outcome = "deferred"
        if (outcomes.get(f.get("id")) or {}).get("state") == "withdrawn":
            outcome = "rejected"
        if outcome == "fixed":
            shas = _SHA.findall(str(said.get("evidence") or "")) if said else []
            commit = shas[-1] if shas else (after or "")[:12] or None
        found.append(
            {"id": f.get("id"), "severity": f.get("severity"), "outcome": outcome, "commit": commit}
        )
    return found


@harmless
def round_answered(key: str | None, entry: dict) -> None:
    """A loop's round has the session's answers (and the reviewer's reply): the outcomes."""
    if not key:
        return
    with _edit(key, create=False, run_id=entry.get("run_id")) as record:
        review = _find(record, entry.get("run_id")) if record else None
        if review is not None:
            review["findings"] = loop_findings(entry)
            review["reply_cost_usd"] = entry.get("reply_cost")


@harmless
def answered(key: str | None, answer: str, at: float, waited_s: float | None) -> None:
    """Billy answered a loop on this change, after it had waited ``waited_s`` for him."""
    if not key:
        return
    with _edit(key, create=False) as record:
        if record is not None:
            record["answers"].append(
                {"answer": answer, "at": iso(at), "waited_s": _round(waited_s)}
            )


def _round(s: float | None) -> float | None:
    return None if s is None else round(max(s, 0.0), 1)


@harmless
def closed(key: str, how: str, reviews: int | None = None) -> None:
    """The change ended without a ship Lumbergh saw: it landed another way, or its branch is
    gone. Its record is kept as it is. ``reviews``: only if it still has that many."""
    with _locked():
        record = _read(_open_path(key))
        if record is not None and reviews in (None, len(record["reviews"])):
            _close(record, how)


@harmless
def renamed(old: str, key: str, branch: str | None) -> None:
    """The change's branch has a new name (review_change carried it over, or carried()). What
    was recorded under the new name before that was seen is of the same change: it joins."""
    with _locked():
        record = _read(_open_path(old))
        if record is None or old == key:
            return
        if later := _read(_open_path(key)):
            _join(record, later)
        record["key"] = key
        if branch and not branch.startswith("detached:"):
            record["branch"] = branch
            record["ticket"] = record["ticket"] or ticket_of(branch)
        _write(_open_path(key), record)
        _open_path(old).unlink(missing_ok=True)


def _join(record: dict, later: dict) -> None:
    def when(r: dict) -> str:
        return r.get("started_at") or r.get("ended_at") or r.get("at") or ""

    for k in ("reviews", "answers"):
        record[k] = sorted(record[k] + later[k], key=when)
    ready = [r["ready_at"] for r in (record, later) if r.get("ready_at")]
    record["ready_at"] = min(ready, default=None)
    for k in ("ticket", *_WHILE_OPEN):
        if later.get(k):
            record[k] = later[k]


# -- where an open record's change is ----------------------------------------------
# A change that loops review has a budget (review_change), whose sweep closes its record too.
# One with only final or neon reviews has none: its record says where it is, and is swept here.


def _open() -> list[dict]:
    d = records_dir()
    found = [r for p in sorted(d.glob("*.json")) if (r := _read(p))] if d.is_dir() else []
    return [r for r in found if not r.get("closed") and not r.get("backfilled")]


def _landed_at(repo: str, branch: str, sha: str) -> bool:
    """A trunk has ``sha`` or its change: the main checkout's commit, unless it is on
    ``branch`` itself, or the default branch. Raises when git can't tell."""
    from lumbergh import review, review_change

    here = review._git(repo, "branch", "--show-current").strip()
    if here != branch and review_change._in_checkout(repo, sha):
        return True
    return review_change._in_trunk(repo, repo, branch, sha)


def _where(repo: str, branch: str | None, head: str | None) -> dict:
    """What an open record keeps of where its change is. ``head`` counts only when no trunk
    has it: a review of uncommitted work is at a commit that landed long ago."""
    where = {"repo_dir": repo}
    try:
        if branch and head and not _landed_at(repo, branch, head):
            where["tip"] = head
    except Exception:
        logger.warning("git can't say whether %s has landed", branch, exc_info=True)
    return where


def _as_change(record: dict, repo: str) -> review_change.Change:
    """The change of an open record, as review_change's own questions take it."""
    from lumbergh import review_change

    branch = record["branch"]
    budget = review_change.load(record["key"])
    tip = record.get("tip") or (budget.tip if budget else None)
    if tip and not review_change._says(repo, "cat-file", "-e", tip):
        tip = None  # amended away, and git has cleared it up since: it can't be asked about
    if not tip:  # so, or a record from before it was kept
        for r in reversed(record["reviews"]):
            head = r.get("head")
            if not head or _git_out(repo, "cat-file", "-t", head) != "commit":
                continue
            # A final review is of commits; the others may be of uncommitted work on a trunk's.
            if r.get("kind") == "final" or not _landed_at(repo, branch, head):
                tip = head
                break
    # When its branch had this name for sure: as a review of it began, or a neon round was told.
    times = [
        epoch(r.get("ended_at") if r.get("kind") == "neon" else r.get("started_at")) or 0.0
        for r in record["reviews"]
    ]
    seen = max([*times, budget.seen if budget else 0.0])
    return review_change.Change(record["key"], repo, branch, tip=tip, seen=seen)


@harmless
def carried(repo: str, branch: str | None) -> None:
    """Before anything is recorded for ``branch``: the open record of the name it had before a
    `git branch -m`, unless that work has landed, is carried on. The server does it too
    (review_change), but only once it looks."""
    from lumbergh import review_change

    if not branch:
        return
    for old in _open():
        name = old.get("branch")
        if not name or name == branch or old["key"] != review_change._key(repo, name):
            continue
        change = _as_change(old, repo)
        if branch not in review_change._renamed_to(change, repo):
            continue
        if not (change.tip and _landed_at(repo, name, change.tip)):
            renamed(old["key"], review_change._key(repo, branch), branch)


def _repo_dir(record: dict) -> str | None:
    from lumbergh import review_change, review_repos

    if record.get("repo_dir"):
        return str(record["repo_dir"])
    # A record from before it was kept: final reviews are of this repo.
    own = review_repos.repo_of(str(Path(__file__).resolve().parent))
    return own if record["key"] == review_change._key(own, record["branch"]) else None


def _settle(record: dict) -> None:
    from lumbergh import review_change

    key, name = record["key"], record.get("branch")
    now = time.time()
    running = any(
        r.get("state") is None and now - (epoch(r.get("started_at")) or 0) < UNDER_WAY
        for r in record["reviews"]
    )
    budget = review_change.load(key)
    if not name or running or (budget and (budget.tip or budget.head)):
        return  # no branch to ask about, a review on it, or its budget's sweep has judged it
    repo = _repo_dir(record)
    if not repo:
        return
    change, n = _as_change(record, repo), len(record["reviews"])
    if change.tip and _landed_at(repo, name, change.tip):
        closed(key, "landed", n)
        return
    names = review_change._renamed_to(change, repo)
    if review_change._deleted(change):  # with a new name there, only once that one landed
        closed(key, "landed" if names else "deleted", n)
    elif len(names) == 1:
        (new_name,) = names
        renamed(key, review_change._key(repo, new_name), new_name)


@harmless
def sweep() -> None:
    """At server start, after the budgets' sweep (review_change): close the open records it
    does not know of whose change landed or whose branch is gone, and carry on those whose
    branch was renamed. What git can't tell stays as it is."""
    for record in _open():
        try:
            _settle(record)
        except Exception as e:
            logger.warning("the open review record of %s is kept: %s", record.get("branch"), e)


# -- what a session tells: neon rounds, and what became of a final review's findings -----


class RecordError(Exception):
    pass


def _identity(workdir: str) -> tuple[str, str, str | None]:
    """(key, repo folder, branch) of the change ``workdir`` is on, its record carried over from
    the branch's earlier name."""
    from lumbergh import review, review_change, review_events

    try:
        repo, branch = review_change._identity(workdir)
    except review.ReviewError as e:
        raise RecordError(str(e)) from e
    name = review_events.branch_name(branch)
    carried(repo, name)
    return review_change._key(repo, branch), repo, name


def neon(
    workdir: str,
    round_no: int,
    verdict: str,
    must_fix: int | None,
    nits: int | None,
    seconds: float | None,
) -> dict:
    """A neon round the session ran (Lumbergh does not see those by itself)."""
    key, repo, branch = _identity(workdir)
    now = time.time()
    head = _git_out(workdir, "rev-parse", "HEAD") or None
    where = _where(repo, branch, head)
    with _edit(key, Path(repo).name, branch) as record:
        assert record is not None
        record.update(where)
        record["ticket"] = record["ticket"] or ticket_of(branch)
        start = now - seconds if seconds else None
        record["ready_at"] = record["ready_at"] or iso(start or now)
        review = new_review(
            "neon",
            model="neon",
            round=round_no,
            started_at=iso(start),
            ended_at=iso(now),
            duration_s=_round(seconds),
            state="done",
            verdict=verdict,
            must_fix=must_fix,
            nits=nits,
            head=head,
        )
        record["reviews"].append(review)
        return review


def outcome(workdir: str, number: int, what: str, commit: str | None) -> dict:
    """What became of finding ``number`` of the change's last final review."""
    if what not in OUTCOMES:
        raise RecordError(f"say one of: {', '.join(OUTCOMES)}")
    if commit:
        sha = _git_out(workdir, "rev-parse", "--verify", "--quiet", f"{commit}^{{commit}}")
        if not sha:
            raise RecordError(f"no commit {commit} here")
        commit = sha[:12]
    elif what == "fixed":
        commit = (_git_out(workdir, "rev-parse", "HEAD") or "")[:12] or None
    key, _repo, _branch = _identity(workdir)
    with _edit(key, create=False) as record:
        finals = [r for r in (record or {}).get("reviews", []) if r.get("kind") == "final"]
        if not finals:
            raise RecordError("this change has no final review on record")
        last = finals[-1]
        items = last["findings"]
        if not 1 <= number <= max(len(items), 1) or not items:
            raise RecordError(f"its last final review has {len(items)} finding(s)")
        item = items[number - 1]
        item["outcome"], item["commit"] = what, commit
        return item


def final_findings(labels: list[str]) -> list[dict]:
    """A final reviewer's findings in order (review_events.labels): numbered from 1, as the
    session names them to ``lb review outcome``."""
    names = {"M": "must_fix", "N": "nit"}
    return [
        {"id": str(i), "severity": names.get(s, s), "outcome": None, "commit": None}
        for i, s in enumerate(labels, 1)
    ]


# -- the ship ----------------------------------------------------------------------


def _git_out(where: str, *args: str) -> str:
    try:
        r = subprocess.run(
            ["git", "-C", where, *args],
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


def _ancestor(where: str, a: str, b: str) -> bool:
    try:
        r = subprocess.run(
            ["git", "-C", where, "merge-base", "--is-ancestor", a, b],
            capture_output=True,
            timeout=GIT_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0


_STAT = re.compile(
    r"(\d+) files? changed(?:, (\d+) insertions?\(\+\))?(?:, (\d+) deletions?\(-\))?"
)


def measure(record: dict, where: str, before: str, tip: str) -> None:
    """Size, first commit, ticket and fix commits, from git: what ``before..tip`` brings."""
    stat = _STAT.search(_git_out(where, "diff", "--shortstat", f"{before}...{tip}"))
    if stat:
        record["files"] = int(stat.group(1))
        record["lines_added"] = int(stat.group(2) or 0)
        record["lines_removed"] = int(stat.group(3) or 0)
    times = [int(t) for t in _git_out(where, "log", "--format=%at", f"{before}..{tip}").split()]
    if times:
        record["first_commit_at"] = iso(min(times))
        made = [int(t) for t in _git_out(where, "log", "--format=%ct", f"{before}..{tip}").split()]
        record["fix_commits"] = _fixes(record, where, tip, made)
    if not record.get("ticket"):
        said = _git_out(
            where, "log", "--format=%(trailers:key=Linear,valueonly)", f"{before}..{tip}"
        )
        m = _TICKET.search(said)
        record["ticket"] = f"QUA-{m.group(1)}" if m else None


def _fixes(record: dict, where: str, tip: str, times: list[int]) -> int | None:
    """Commits made after the first review: those the commit it reviewed does not have, or,
    where that commit is not in the ship (rebased), those committed after it was asked for."""
    first = next((r["head"] for r in record.get("reviews") or [] if r.get("head")), None)
    if first and _ancestor(where, first, tip):
        n = _git_out(where, "rev-list", "--count", f"{first}..{tip}")
        if n.isdigit():
            return int(n)
    ready = epoch(record.get("ready_at"))
    return sum(1 for t in times if t > ready) if ready else None


LANDED_GRACE = 6 * 3600
UNDER_WAY = 3600  # a review with no end for longer than this was lost, not running


def _shippable(record: dict, now: float) -> bool:
    """Open, or closed as landed just now: the ship's own restart (lb-ship step 5) sweeps the
    changes, and sees this one landed before the ship can say it shipped it."""
    if record.get("backfilled"):  # never written again (review_record_backfill.save_new)
        return False
    if not record.get("closed"):
        return True
    closed_at = epoch(record.get("closed_at")) or 0
    return (
        record["closed"] == "landed"
        and not record.get("ship_tag")
        and now - closed_at <= LANDED_GRACE
    )


def _in_ship(record: dict, where: str, before: str, target: str, branch: str | None) -> str | None:
    """The commit of ``record``'s change that this ship brings, or None when it is not in it:
    by its branch, by a commit it was reviewed at, or by the tree it was reviewed at."""
    if branch and record.get("branch") == branch:
        return target
    heads = [r["head"] for r in reversed(record.get("reviews") or []) if r.get("head")]
    for head in heads:
        if _ancestor(where, head, target) and not _ancestor(where, head, before):
            return head
    # A PR squashed or rebased on GitHub (--fork-tip, no branch): its commits are not in the
    # ship, but the tree it was reviewed at is what lands, as the ship receipt is keyed.
    tree = _git_out(where, "rev-parse", f"{target}^{{tree}}")
    if tree and any(_git_out(where, "rev-parse", f"{h}^{{tree}}") == tree for h in heads):
        return target
    return None


def receipt_review(path: Path) -> dict | None:
    """The final review a ship receipt (ship_review.write_receipt) tells: its verdict, model,
    cost when it says it, counts and the time it was written. Nothing of its text."""
    from lumbergh import review_events

    try:
        text = path.read_text()
        at = path.stat().st_mtime
    except OSError:
        return None
    lines = text.splitlines()
    if not lines or lines[0].strip() not in ("SHIP", "HOLD"):
        return None
    head = {}
    for line in lines[1:4]:
        name, eq, value = line.partition("=")
        if eq and name in ("base", "reviewer", "cost_usd"):
            head[name] = value.strip()
    model = (head.get("reviewer") or "").removeprefix("claude ").split(" (")[0] or None
    try:
        cost = float(head["cost_usd"]) if head.get("cost_usd") not in (None, "", "?") else None
    except ValueError:
        cost = None
    could_not = any(ln.startswith("The review could not run") for ln in lines[1:6])
    labels = [] if could_not else review_events.labels(text)
    return new_review(
        "final",
        model=model,
        ended_at=iso(at),
        state="failed" if could_not else "done",
        verdict=None if could_not else lines[0].strip(),
        must_fix=None if could_not else labels.count("M"),
        nits=None if could_not else labels.count("N"),
        cost_usd=cost,
        findings=final_findings(labels),
    )


def _one_line(records: list[dict]) -> str:
    """What the ship log says of the reviews of what shipped."""
    if not records:
        return "reviews: none on record"
    reviews = [r for rec in records for r in rec.get("reviews") or []]
    kinds = [f"{k} {n}" for k in KINDS if (n := sum(1 for r in reviews if r.get("kind") == k))]
    costs = [r["cost_usd"] for r in reviews if r.get("cost_usd") is not None]
    costs += [r["reply_cost_usd"] for r in reviews if r.get("reply_cost_usd") is not None]
    ready = [epoch(rec.get("ready_at")) for rec in records if rec.get("ready_at")]
    shipped = max((epoch(rec.get("shipped_at")) or 0) for rec in records)
    fixes = _sum(rec.get("fix_commits") for rec in records)
    parts = [f"reviews {len(reviews)}" + (f" ({', '.join(kinds)})" if kinds else "")]
    if costs:
        unknown = sum(1 for r in reviews if r.get("cost_usd") is None)
        parts.append(f"${sum(costs):.2f}" + (f" (+{unknown} unknown)" if unknown else ""))
    if ready and shipped:
        parts.append(f"ready to ship {duration(shipped - min(r for r in ready if r))}")
    if fixes is not None:
        parts.append(f"{fixes} fix commit{'s' if fixes != 1 else ''}")
    lead = f"{len(records)} changes: " if len(records) > 1 else ""
    return lead + ", ".join(parts)


def shipped(
    where: str,
    before: str,
    target: str,
    tag: str,
    branch: str | None = None,
    receipts: Path | None = None,
) -> str:
    """A ship landed ``before..target`` as ``tag``: close the records of the changes in it, and
    say in one line what their reviews were. A ship with none on record gets one, from its
    receipt."""
    from lumbergh import review_change, review_repos

    repo = review_repos.repo_of(where)
    name = Path(repo).name
    now = time.time()
    done = []
    with _locked():
        for path in sorted(records_dir().glob("*.json")):
            record = _read(path)
            if not record or record.get("repo") != name or not _shippable(record, now):
                continue
            tip = _in_ship(record, where, before, target, branch)
            if tip is None:
                continue
            record["shipped_at"], record["ship_tag"] = iso(now), tag
            record["branch"] = record.get("branch") or branch
            measure(record, where, before, tip)
            if record.get("closed"):  # the restart saw it land first: it is this ship's
                record["closed"] = "shipped"
                _write(path, record)
            else:
                _close(record, "shipped", now)
            done.append(record)
        if not done:
            key = review_change._key(repo, branch or f"ship:{tag}")
            record = new(key, name, branch)
            tree = _git_out(where, "rev-parse", f"{target}^{{tree}}")
            got = receipt_review(receipts / tree) if receipts and tree else None
            if got:
                got["head"] = target
                record["reviews"].append(got)
                record["ready_at"] = got["ended_at"]
            record["shipped_at"], record["ship_tag"] = iso(now), tag
            measure(record, where, before, target)
            _close(record, "shipped", now, was_open=False)
            done.append(record)
    return _one_line(done)


# -- stats -------------------------------------------------------------------------


def duration(s: float | None) -> str:
    if s is None:
        return "-"
    s = int(s)
    if s < 3600:
        return f"{s // 60}m"
    if s < 86400:
        return f"{s // 3600}h{s % 3600 // 60:02d}m"
    return f"{s // 86400}d{s % 86400 // 3600:02d}h"


def _name(record: dict) -> str:
    name = (
        record.get("branch")
        or record.get("ship_tag")
        or record.get("session")
        or record.get("repo")
        or record["key"][:10]
    )
    ticket = record.get("ticket")
    return f"{name} ({ticket})" if ticket and ticket.lower() not in name.lower() else name


def _cell(v: Any, money: bool = False) -> str:
    if v is None:
        return "-"
    return f"${v:.2f}" if money else str(v)


def table(records: list[dict]) -> str:
    """One line per change, then the averages over those that know each column."""
    head = ["change", "repo", "reviews", "L/F/N", "must", "nits", "cost", "ready→ship",
            "waited", "fixes", "size", "ship"]  # fmt: skip
    rows = []
    for rec in records:
        t = totals(rec)
        kinds = "/".join(str(t.get(f"{k}_reviews", 0)) for k in ("loop", "final", "neon"))
        if t.get("single_reviews"):
            kinds += f" +{t['single_reviews']}s"
        size = f"{rec['files']}f +{rec['lines_added']}/-{rec['lines_removed']}" if rec.get(
            "files"
        ) is not None else "-"  # fmt: skip
        cost = _cell(t["cost_usd"], money=True)
        if t["cost_usd"] is not None and t["cost_known"] < t["reviews"]:
            cost += "+?"
        rows.append([
            _name(rec)[:40], rec.get("repo") or "-", str(t["reviews"]), kinds,
            _cell(t["must_fix"]), _cell(t["nits"]), cost, duration(t["ready_to_ship_s"]),
            duration(t["waited_on_billy_s"]), _cell(t["fix_commits"]), size,
            rec.get("ship_tag") or rec.get("closed") or ("?" if rec.get("backfilled") else "open"),
        ])  # fmt: skip
    avg = averages(records)
    rows.append([
        f"average of {len(records)}", "", _cell(avg["reviews"]), "", _cell(avg["must_fix"]),
        _cell(avg["nits"]), _cell(avg["cost_usd"], money=True), duration(avg["ready_to_ship_s"]),
        duration(avg["waited_on_billy_s"]), _cell(avg["fix_commits"]), "", "",
    ])  # fmt: skip
    widths = [max(len(r[i]) for r in [head, *rows]) for i in range(len(head))]
    out = ["  ".join(c.ljust(w) for c, w in zip(r, widths, strict=True)).rstrip()
           for r in [head, *rows]]  # fmt: skip
    out.insert(1, "  ".join("-" * w for w in widths))
    out.insert(-1, out[1])
    return "\n".join(out)


def averages(records: list[dict]) -> dict:
    cols = ("reviews", "must_fix", "nits", "cost_usd", "ready_to_ship_s", "waited_on_billy_s",
            "fix_commits")  # fmt: skip
    all_totals = [totals(r) for r in records]
    out: dict[str, float | None] = {}
    for c in cols:
        known = [t[c] for t in all_totals if t.get(c) is not None]
        out[c] = round(sum(known) / len(known), 2) if known else None
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="The durable review record of a change")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ship = sub.add_parser("ship", help="close the records of what a ship landed")
    ship.add_argument("--repo", required=True)
    ship.add_argument("--from", dest="before", required=True)
    ship.add_argument("--to", dest="target", required=True)
    ship.add_argument("--tag", required=True)
    ship.add_argument("--branch")
    ship.add_argument("--receipts")
    args = ap.parse_args(argv)
    try:
        line = shipped(
            args.repo,
            args.before,
            args.target,
            args.tag,
            args.branch or None,
            Path(args.receipts) if args.receipts else None,
        )
    except Exception as e:  # the ship has landed: say so, never fail it
        logger.warning("the review record of a ship was not written", exc_info=True)
        print(f"reviews: not recorded ({type(e).__name__})")
        return 1
    print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
