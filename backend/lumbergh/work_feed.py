"""The work board's one event feed: facts gathered, work_state applied, changes streamed.

``gather()`` reads what Lumbergh already tracks (sessions, idle/hook state, review jobs
and loops, ship receipts, prod, the comms log) into one facts dict per session and runs
work_state over it. ``diff()`` turns two such pictures into the events between them, and
``snapshot()`` is the picture as one event. ``Hub`` polls while anyone listens and fans
the events out to every subscriber: GET /api/work/events (SSE) and `lb work record`.

Event format, version 1 (one JSON object each, ``t`` in epoch seconds):

    snapshot  items[], sessions[], sends[], review_runs[]   the whole picture; always first
    session   name kind role repo parent branch ticket state   (state "gone": it left)
    stage     item stage by note since
    flag      item flag(needs_you|problem) on why [attach]
    send      id from to at label text
    send_end  id why(receiver_idle|stage|end_line|superseded)
    blurb     name text
    review    item reviewer round phase(start|end) verdict(ship|fix|failed) findings
    review_run      run_id session repo branch reviewer(loop|final) model round resumed
    review_run_end  run_id state(done|failed|interrupted|timeout)
                    verdict(CLEAN|FINDINGS for loop, SHIP|HOLD for final) must_fix nits cost_usd
                    tokens_in tokens_out duration_s change_cost_usd change_rounds round_cap
    review_answer   session branch answer(go|stop|pivot) at

A ``review_run`` is one reviewer process (lumbergh.review_events); the snapshot's are those
still going. Only a ``done`` one has a verdict and counts: ``nits`` are the findings called
that, ``must_fix`` all others. Any value the reviewer or git did not give is null; ``session``
and ``round`` can be for a final one, which has no cap. The hand-back of a loop's review is a
``send`` from ``rev:<run_id>``. None of them says what a review found.

``attach`` is there only when a said needs-you came with files (`lb stage --attach`): their
absolute paths on this machine. An item's needs_you in the snapshot carries it the same way.
When a review loop waits for Billy, needs_you carries ``answers`` (what POST
/api/sessions/{name}/answer takes), ``findings`` (the open ones: id severity text), ``review``
(the last review's file) and ``diff`` (Lumbergh's page with the change's diff).

A view keeps nothing beyond what these build, so replaying a recorded file from the
start gives exactly what the live view showed.
"""

from __future__ import annotations

import asyncio
import logging
import subprocess
import time
from datetime import datetime
from pathlib import Path

from lumbergh import comms, review_events, work_state

logger = logging.getLogger(__name__)

VERSION = 1
POLL_SECONDS = 2.0
GIT_REFRESH_SECONDS = 30.0
GIT_TIMEOUT = 5
QUEUE_MAX = 500


def _epoch(value) -> float | None:
    if value is None:
        return None
    if isinstance(value, int | float):
        return float(value)
    try:
        return datetime.fromisoformat(str(value)).timestamp()
    except ValueError:
        return None


# --- git facts, refreshed at most every GIT_REFRESH_SECONDS per worktree -------------

_git_cache: dict[str, tuple[float, dict]] = {}


def _git(cwd: str, *args: str) -> str | None:
    try:
        out = subprocess.run(
            ["git", "-C", cwd, *args],
            capture_output=True,
            text=True,
            errors="replace",  # a diff holds files' raw bytes, not always UTF-8
            timeout=GIT_TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def _is_ancestor(cwd: str, a: str, b: str) -> bool:
    try:
        return (
            subprocess.run(
                ["git", "-C", cwd, "merge-base", "--is-ancestor", a, b],
                capture_output=True,
                timeout=GIT_TIMEOUT,
            ).returncode
            == 0
        )
    except (OSError, subprocess.SubprocessError):
        return False


# Reflog entries that made a commit on the branch: its own work, as opposed to a reset,
# checkout, pull or fast-forward that only moved it onto someone else's commits.
_OWN_ENTRY = ("commit", "cherry-pick", "rebase (pick)", "rebase (reword)", "rebase (squash)",
              "rebase (fixup)", "revert")  # fmt: skip
REFLOG_DEPTH = 200


def _last_own_commit(workdir: str) -> str | None:
    """The newest commit the worktree itself made, from its HEAD reflog (kept by git, so
    it is there whether or not anyone had a board open at the time)."""
    out = _git(workdir, "log", "-g", f"-n{REFLOG_DEPTH}", "--format=%H %gs", "HEAD")
    for line in (out or "").splitlines():
        sha, _, subject = line.partition(" ")
        if subject.startswith(_OWN_ENTRY):
            return sha
    return None


# Prod commits looked at for a squashed ship, newest first: enough for days of ships
# since a branch's merge base, and a bound on the work a stale base could cost.
PATCH_SCAN_COMMITS = 200
_patch_cache: dict[tuple[str, str], bool] = {}


def _patch_ids(repo: str, patch: str) -> set[str] | None:
    """`git patch-id --stable` of a diff or a `git log -p`: the change itself, whatever
    commit or line numbers it landed with. None when git could not say."""
    try:
        out = subprocess.run(
            ["git", "-C", repo, "patch-id", "--stable"],
            input=patch,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=GIT_TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return {line.split()[0] for line in out.stdout.splitlines() if line.strip()}


def _shipped_as_patches(repo: str, head: str, prod: str) -> bool:
    """Prod has this branch's change though not its commits: every commit's patch is in
    prod (a rebased ship, `git cherry`), or the whole change is one prod commit since the
    merge base (a squashed ship, by patch-id)."""
    key = (head, prod)
    if key in _patch_cache:
        return _patch_cache[key]
    shipped = False
    base = _git(repo, "merge-base", head, prod)
    answers: list = [base]
    if base and base != head:
        answers.append(_git(repo, "cherry", prod, head, base))
        cherry = (answers[-1] or "").splitlines()
        shipped = bool(cherry) and all(line.startswith("-") for line in cherry)
        if not shipped:
            patch = _git(repo, "diff", "--no-color", base, head)
            whole = _patch_ids(repo, patch or "")
            log = _git(
                repo, "log", "-p", "--no-merges", "--no-color",
                f"-n{PATCH_SCAN_COMMITS}", f"{base}..{prod}",
            )  # fmt: skip
            landed = _patch_ids(repo, log or "")
            shipped = bool(whole and landed and whole & landed)
            answers += [patch, log, whole, landed]
    if shipped or None not in answers:  # a git call that timed out is asked again
        _patch_cache[key] = shipped
    return shipped


def git_facts(workdir: str, parent_repo: str | None) -> dict:
    """head and tree; own_work: prod (the parent repo's checked-out branch) does not
    contain the tip yet; shipped: the branch still sits on the last commit it made
    itself, and prod contains it, or its change (squashed or rebased: same patches). Ancestry alone can't tell a shipped branch from one
    reset to a newer prod: both have a HEAD that prod contains."""
    now = time.monotonic()
    key = f"{workdir}\0{parent_repo}"
    hit = _git_cache.get(key)
    if hit and now - hit[0] < GIT_REFRESH_SECONDS:
        return hit[1]
    facts: dict = {"head": None, "tree": None, "own_work": False, "shipped": False}
    out = _git(workdir, "rev-parse", "HEAD", "HEAD^{tree}")
    if out and len(out.split()) == 2:
        facts["head"], facts["tree"] = out.split()
    head = facts["head"]
    prod = _git(parent_repo, "rev-parse", "HEAD") if head and parent_repo else None
    if head and prod and parent_repo:
        on_own_work = _last_own_commit(workdir) == head
        if head == prod or _is_ancestor(parent_repo, head, prod):
            # A worktree reset to prod for its next task has moved off its last commit.
            facts["shipped"] = on_own_work
        elif on_own_work and _shipped_as_patches(parent_repo, head, prod):
            facts["shipped"] = True  # squashed or rebased into prod
        else:
            facts["own_work"] = True
    _git_cache[key] = (now, facts)
    return facts


def _receipt(tree: str | None) -> tuple[str | None, float | None]:
    """The ship receipt's verdict for ``tree``, and when it was written (its file's mtime),
    so a said stage newer or older than it can be told apart."""
    if not tree:
        return None, None
    from lumbergh import ship_review

    verdict = ship_review.receipt(tree)
    if verdict is None:
        return None, None
    try:
        return verdict, (ship_review.receipts_dir() / tree).stat().st_mtime
    except OSError:
        return verdict, None


_tip_trees: dict[str, str | None] = {}


def _waiting_pr_tree() -> str | None:
    """The tree of a merged PR that waits for "ship", if ship_watch says one does."""
    from lumbergh import ship_watch

    state = ship_watch.read_state()
    tip = state.get("tip")
    if state.get("state") != "waiting" or not isinstance(tip, str):
        return None
    if tip not in _tip_trees:
        _tip_trees[tip] = _git(str(ship_watch.REPO), "rev-parse", f"{tip}^{{tree}}")
    return _tip_trees[tip]


# --- facts --------------------------------------------------------------------------


def _job_facts(name: str) -> dict | None:
    from lumbergh import review

    job = review.get(name)
    if job is None:
        return None
    verdict = review.summarize(job.review)["verdict"] if job.review else None
    return {
        "state": job.state,
        "reviewer": job.reviewer,
        "verdict": verdict,
        "started_at": _epoch(job.started_at),
        "finished_at": _epoch(job.finished_at),
        "error": job.error,
        "findings": len(job.findings or []),
        "head": job.head,
    }


def _loop_facts(name: str) -> dict | None:
    from lumbergh import review_loop

    loop = review_loop.get(name)
    if loop is None:
        return None
    return {
        "state": loop.state,
        "reason": loop.reason,
        "rounds": review_loop.rounds_used(loop),
        # The tip the last round reviewed: a ship verdict is for that tip only.
        "head": (loop.rounds[-1].get("head") if loop.rounds else None),
        "waiting": loop.waiting,
        "started_at": _epoch(loop.started_at),
        "finished_at": _epoch(loop.finished_at),
        "ask": review_loop.ask(loop),
        "answer": (loop.answer or {}).get("answer") or _elsewhere(loop),
        "open": review_loop.open_brief(loop) if loop.state != "running" else [],
        "review": loop.rounds[-1].get("path") if loop.rounds else None,
        "diff": review_loop.diff_link(loop),
    }


_changes_seen: dict[str, tuple[float, bool]] = {}


def _elsewhere(loop) -> str | None:
    """A loop that asks, on a branch its folder has left: it is not this card's to ask."""
    from lumbergh import review_change

    if loop.state == "running" or not loop.change or not Path(loop.workdir).is_dir():
        return None
    now = time.monotonic()
    key = f"{loop.workdir}\0{loop.change}"
    hit = _changes_seen.get(key)
    if not hit or now - hit[0] >= GIT_REFRESH_SECONDS:
        try:
            here = review_change.is_of(loop.change, loop.workdir)
        except Exception:  # its record can't be read: the card still shows, and asks
            logger.warning("could not tell which change %s is on", loop.key, exc_info=True)
            here = True
        hit = _changes_seen[key] = (now, here)
    return None if hit[1] else "another branch"


def session_facts(name: str, meta: dict, live: dict, stored_by_workdir: dict) -> dict:
    """Every fact work_state reads, for one session."""
    from lumbergh import last_reply, review_auto, said_stage, worktrees
    from lumbergh.idle_monitor import idle_monitor

    workdir = meta.get("workdir") or ""
    parent_repo = meta.get("worktree_parent_repo")
    kind = work_state.kind_of(name, workdir, meta.get("kind"))
    since = idle_monitor.state_since_seconds(name)
    reply, _at = last_reply.get(name)
    facts: dict = {
        "name": name,
        "kind": kind,
        "type": meta.get("type", "direct"),
        "workdir": workdir,
        "repo": Path(parent_repo or workdir).name or None,
        "branch": meta.get("worktree_branch"),
        "parent": stored_by_workdir.get(_resolved(parent_repo)) if parent_repo else None,
        "alive": name in live,
        "state": idle_monitor.get_state(name).value,
        "state_since": time.time() - since if since is not None else None,
        "activity_at": idle_monitor.last_activity_at(name),
        "needs_answer": idle_monitor.needs_answer_reason(name),
        "said": said_stage.get(name),
        "last_reply": reply,
        "delivered": reply is not None or last_reply.last_activity(name) is not None,
    }
    if work_state.role_of(facts) != "item":
        return facts
    facts["prompt_at"] = said_stage.prompt_at(name)
    facts["input_at"] = idle_monitor.last_input_at(name)
    entry = (worktrees.get_entry(Path(workdir)) if workdir else None) or {}
    facts["has_brief"] = bool(entry.get("brief_path"))
    facts["job"] = _job_facts(name)
    facts["loop"] = _loop_facts(name)
    facts["in_line"] = name in review_auto.waiting()
    if workdir and Path(workdir).is_dir():
        git = git_facts(workdir, parent_repo)
        facts["shipped"] = git["shipped"]
        facts["head"] = git["head"]
        # A receipt counts only for work prod lacks: a branch sitting at prod's tip would
        # otherwise show "ready" on the receipt of the ship that made that tip.
        facts["receipt"], facts["receipt_at"] = (
            _receipt(git["tree"]) if git["own_work"] else (None, None)
        )
        facts["tree"] = git["tree"] if git["own_work"] else None
    return facts


def _resolved(path: str | None) -> str | None:
    if not path:
        return None
    try:
        return str(Path(path).resolve())
    except (OSError, ValueError):
        return path


def _review_of(facts: dict) -> dict:
    """The review fields the feed diffs to emit review start/end events."""
    job = facts.get("job") or {}
    loop = facts.get("loop") or {}
    running = job.get("state") == "running"
    rounds = int(loop.get("rounds") or 0) if loop else 0
    round_no = (rounds + 1 if running else rounds) if loop else (1 if job else 0)
    verdict = None
    if job.get("state") == "error":
        verdict = "failed"
    elif job.get("verdict") == "ship":
        verdict = "ship"
    elif job.get("state") in ("ready", "sent", "answered"):
        verdict = "fix"
    return {
        "running": running,
        "reviewer": job.get("reviewer"),
        "round": round_no,
        "verdict": verdict,
        "findings": job.get("findings", 0),
    }


def gather(now: float | None = None) -> dict:
    """The current picture: {"items": {name: item}, "sessions": {name: session},
    "sends": {id: send}, "runs": {id: run}, "answers": {id: answer}}."""
    from lumbergh.routers.sessions import get_live_sessions, get_stored_sessions

    now = time.time() if now is None else now
    live = get_live_sessions()
    stored = get_stored_sessions()
    for name in live:
        stored.setdefault(name, {"name": name})
    by_workdir = {
        _resolved(m.get("workdir")): n
        for n, m in stored.items()
        if m.get("workdir") and m.get("type", "direct") != "worktree"
    }
    pr_tree = _waiting_pr_tree()
    items: dict[str, dict] = {}
    sessions: dict[str, dict] = {}
    for name, meta in stored.items():
        if name not in live and meta.get("type") != "worktree":
            continue  # a stopped plain session is not on the board
        try:
            facts = session_facts(name, meta, live, by_workdir)
        except Exception:
            logger.warning("work feed: could not read %s", name, exc_info=True)
            continue
        if pr_tree and facts.get("tree") == pr_tree:
            facts["pr_waiting"] = True
        role = work_state.role_of(facts)
        sessions[name] = {
            "name": name,
            "kind": facts["kind"],
            "role": role,
            "repo": facts.get("repo"),
            "parent": facts.get("parent"),
            "branch": facts.get("branch"),
            "ticket": work_state.ticket_of(facts.get("branch"), name),
            "state": facts["state"] if facts.get("alive") else "dead",
            "blurb": work_state.blurb_of(facts, now),
        }
        if role == "item":
            item = work_state.derive(facts, now)
            item["review"] = _review_of(facts)
            item["state_since"] = facts.get("state_since")
            items[name] = item
    sends = {}
    for e in comms.recent(now=now):
        sends[e["id"]] = {
            "id": e["id"],
            "from": e["from"],
            "to": e["to"],
            "at": e["at"],
            "label": "other",
            "text": "",
            "ended_at": e["ended_at"],
            "why": e["why"],
        }
    return {
        "items": items,
        "sessions": sessions,
        "sends": sends,
        "runs": review_events.runs(),
        "answers": review_events.answers(),
    }


# --- events -------------------------------------------------------------------------


def _ev(t: float, event_type: str, **fields) -> dict:
    return {"v": VERSION, "t": round(t, 3), "type": event_type, **fields}


_SESSION_KEYS = ("kind", "role", "repo", "parent", "branch", "ticket", "state")


def _session_fields(s: dict) -> dict:
    return {"name": s["name"], **{k: s.get(k) for k in _SESSION_KEYS}}


def _item_public(item: dict) -> dict:
    keep = (
        "item", "name", "kind", "repo", "branch", "ticket", "state", "stage", "by", "note",
        "since", "needs_you", "problem", "blurb", "rounds",
    )  # fmt: skip
    return {k: item.get(k) for k in keep}


def _send_public(s: dict) -> dict:
    return {k: s[k] for k in ("id", "from", "to", "at", "label", "text")}


def snapshot(picture: dict, now: float) -> dict:
    return _ev(
        now,
        "snapshot",
        items=[_item_public(i) for i in picture["items"].values()],
        sessions=[
            {**_session_fields(s), "blurb": s.get("blurb")} for s in picture["sessions"].values()
        ],
        sends=[_send_public(s) for s in picture["sends"].values() if s["ended_at"] is None],
        review_runs=[r["start"] for r in picture.get("runs", {}).values() if not r["end"]],
    )


def diff(prev: dict, cur: dict, now: float) -> list[dict]:
    """The events that take a view from ``prev`` to ``cur``."""
    return [
        *_session_events(prev["sessions"], cur["sessions"], now),
        *_item_events(prev["items"], cur["items"], now),
        *_blurb_events(prev["sessions"], cur["sessions"], now),
        *_run_events(prev.get("runs", {}), cur.get("runs", {}), now),
        *_send_events(prev["sends"], cur["sends"], now),
        *(
            _ev(now, "review_answer", **a)
            for aid, a in cur.get("answers", {}).items()
            if aid not in prev.get("answers", {})
        ),
    ]


def _session_events(ps: dict, cs: dict, now: float) -> list[dict]:
    out = [
        _ev(now, "session", **_session_fields(s))
        for name, s in cs.items()
        if name not in ps or any(ps[name].get(k) != s.get(k) for k in _SESSION_KEYS)
    ]
    out.extend(_ev(now, "session", name=name, state="gone") for name in ps.keys() - cs.keys())
    return out


_FLAG_KEYS = ("why", "attach", "findings", "review", "diff")


def _flag_changed(was: dict, now_f: dict) -> bool:
    if bool(was.get("on")) != now_f["on"]:
        return True
    return now_f["on"] and any(was.get(k) != now_f.get(k) for k in _FLAG_KEYS)


def _item_events(pi: dict, ci: dict, now: float) -> list[dict]:
    out: list[dict] = []
    for name, item in ci.items():
        old = pi.get(name) or {}
        if any(old.get(k) != item.get(k) for k in ("stage", "by", "note")):
            stage = {k: item.get(k) for k in ("stage", "by", "note", "since")}
            out.append(_ev(now, "stage", item=name, **stage))
        out.extend(
            _ev(now, "flag", item=name, flag=flag, **item[flag])
            for flag in ("needs_you", "problem")
            if _flag_changed(old.get(flag) or {}, item[flag])
        )
        out.extend(_review_events(name, old.get("review") or {}, item.get("review") or {}, now))
    return out


def _blurb_events(ps: dict, cs: dict, now: float) -> list[dict]:
    """A changed blurb; a new session's only when it has one (the snapshot or its session
    event already says it has none)."""
    return [
        _ev(now, "blurb", name=name, text=s.get("blurb") or "")
        for name, s in cs.items()
        if (ps.get(name) or {}).get("blurb") != s.get("blurb") and (name in ps or s.get("blurb"))
    ]


def _send_events(psd: dict, csd: dict, now: float) -> list[dict]:
    out: list[dict] = []
    for sid, s in csd.items():
        old = psd.get(sid)
        if old is None and s["ended_at"] is None:
            out.append(_ev(now, "send", **_send_public(s)))
        elif old is not None and old["ended_at"] is None and s["ended_at"] is not None:
            out.append(_ev(now, "send_end", id=sid, why=s["why"]))
    # Aged out of the comms log (30 min, or pushed out by newer ones) while still open.
    out.extend(
        _ev(now, "send_end", id=sid, why="expired")
        for sid, old in psd.items()
        if sid not in csd and old["ended_at"] is None
    )
    return out


def _run_events(pr: dict, cr: dict, now: float) -> list[dict]:
    """Both events of a run that began and ended since the last picture."""
    out = []
    for run_id, run in cr.items():
        old = pr.get(run_id)
        if old is None:
            out.append(_ev(now, "review_run", **run["start"]))
        if run["end"] and not (old and old["end"]):
            out.append(_ev(now, "review_run_end", **run["end"]))
    return out


def _review_events(name: str, old: dict, new: dict, now: float) -> list[dict]:
    base = {"item": name, "reviewer": new.get("reviewer"), "round": new.get("round")}
    if new.get("running") and not old.get("running"):
        return [_ev(now, "review", **base, phase="start", verdict=None, findings=None)]
    if old.get("running") and not new.get("running") and new.get("verdict"):
        end = {"phase": "end", "verdict": new["verdict"], "findings": new.get("findings")}
        return [_ev(now, "review", **base, **end)]
    return []


def stamp_since(picture: dict, previous: dict, now: float) -> None:
    """Give each item the time it entered its stage: kept from ``previous`` while the
    stage holds, the evidence time (or the state's start) on first sight, now on a change."""
    for name, item in picture["items"].items():
        old = previous["items"].get(name)
        if old and old.get("stage") == item["stage"]:
            item["since"] = old.get("since")
        elif old:
            # Changed since the last picture, which may be hours old (the board was
            # closed): the evidence time if it is after that picture's stamp, else now.
            at = item.get("stage_at")
            last = float(old.get("since") or 0)
            item["since"] = round(at if at and last < at <= now else now, 3)
        else:
            item["since"] = round(item.get("stage_at") or item.get("state_since") or now, 3)


EMPTY: dict = {"items": {}, "sessions": {}, "sends": {}, "runs": {}, "answers": {}}


class Hub:
    """Polls while anyone listens; every subscriber gets the snapshot, then changes."""

    def __init__(self, gather_fn=gather, poll: float = POLL_SECONDS):
        self._gather = gather_fn
        self._poll = poll
        self._picture: dict = EMPTY
        # The last picture's items, kept while nobody listens: only for when each card
        # entered its stage, so reopening the board doesn't restart every card at 0s.
        self._kept: dict = EMPTY
        self._subs: set[asyncio.Queue] = set()
        self._task: asyncio.Task | None = None
        self._lock = asyncio.Lock()

    async def _refresh(self) -> None:
        """Gather, and hand every subscriber the events since the last picture."""
        async with self._lock:
            now = time.time()
            cur = await asyncio.to_thread(self._gather, now)
            stamp_since(cur, self._picture if self._picture is not EMPTY else self._kept, now)
            events = diff(self._picture, cur, now) if self._picture is not EMPTY else []
            self._picture = cur
        for q in list(self._subs):
            for e in events:
                try:
                    q.put_nowait(e)
                except asyncio.QueueFull:
                    # A reader this far behind is dropped: its stream ends (see
                    # subscribed) and a reconnect starts it again from a fresh snapshot.
                    self._subs.discard(q)
                    break

    async def subscribe(self) -> tuple[dict, asyncio.Queue]:
        await self._refresh()
        q: asyncio.Queue = asyncio.Queue(maxsize=QUEUE_MAX)
        self._subs.add(q)
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run())
        return snapshot(self._picture, time.time()), q

    def subscribed(self, q: asyncio.Queue) -> bool:
        return q in self._subs

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subs.discard(q)

    async def current(self) -> dict:
        await self._refresh()
        return snapshot(self._picture, time.time())

    async def _run(self) -> None:
        while self._subs:
            await asyncio.sleep(self._poll)
            try:
                await self._refresh()
            except Exception:
                logger.warning("work feed: refresh failed", exc_info=True)
        # Nobody listens: forget the picture, so the next listener's first refresh is a
        # fresh start rather than a diff against something minutes old.
        self._kept, self._picture = self._picture, EMPTY


hub = Hub()
