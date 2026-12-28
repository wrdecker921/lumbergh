"""The pull-request queue: how every PR is reviewed, one or several, run ahead of the user.

Each ticked PR goes through two steps, unattended:

1. the first pass, the same fresh reviewer over the same throwaway copy of the PR
   (``review_prs.start_review``);
2. the second opinion, in a new Claude session of its own: the same hand-back line typed
   into it, so the answer is waiting in that session's terminal.

The user's own session is never typed into, and nothing here writes to GitHub.

At most MAX_RUNNING PRs are worked on at once and MAX_OPEN sit in the queue, because every
open session is some 300 MB of memory. A second-opinion session works in a worktree of its own,
on no branch, at the commit the user's checkout is on (a "desk"), not in that checkout: there
it would become the conversation the user's ``claude --continue`` resumes. It is not the PR's
copy either, whose .claude settings are someone else's. The session nests under the repo's.

Nothing polls while the queue is empty or finished: one thread per PR being worked on, and
one timer for the hourly clean-up. The queue is a small JSON file, so a restart leaves a row
that went on, or one that says why it stopped and can be tried again.
"""

from __future__ import annotations

import contextlib
import json
import logging
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from lumbergh import review, review_prs, usage
from lumbergh.constants import TMUX_CMD
from lumbergh.idle_detector import SessionState

logger = logging.getLogger(__name__)

MAX_RUNNING = 2
MAX_OPEN = 8
# A PR is not started with less memory than this available (Linux; elsewhere not checked).
MIN_FREE_MB = 1000
READY_TIMEOUT = 120  # for Claude to start in a new session; a busy laptop is slow
ANSWER_TIMEOUT = 1800
STOP_TRIES = 3  # times Escape is pressed in a session that is out of time
# How long each gets to work. Claude's hooks do not report an Escape: the idle monitor only
# believes it after the screen has been still for HOOK_STALE_WORKING_SECONDS (30).
STOP_SECONDS = 40.0
POLL_SECONDS = 3.0
HELD_RETRY_SECONDS = 30
SWEEP_SECONDS = 3600
FAILED_KEEP_SECONDS = 24 * 3600
READY_KEEP_SECONDS = 3 * 24 * 3600
# How long the session must sit still before "idle" or "asking" is believed.
IDLE_SETTLE = 30.0
ASKING_SETTLE = 10.0

# queued -> first_pass -> opinion -> ready; asking = the session stopped on a question;
# failed at any step, with the reason in ``note``.
# The second opinion reads other people's code and comments with nobody watching. Whatever a
# machine's own settings allow, these wait for a person's yes in its terminal. They only compare
# how a command begins; hooks/pr_opinion_guard.py reads all of it, and these are what is left if
# that cannot run.
ASK_FIRST = [
    "Bash(git push:*)",
    "Bash(gh api:*)",
    *(f"Bash(gh {what}:*)" for what in ("issue", "release", "repo", "run", "workflow", "gist")),
    "Bash(curl:*)",
    "Bash(wget:*)",
    "Bash(lb:*)",
    "Bash(lb-send:*)",
    "Bash(tmux:*)",
    "WebFetch",
    "WebSearch",
    *(
        f"Bash(gh pr {verb}:*)"
        for verb in (
            "close",
            "comment",
            "create",
            "edit",
            "lock",
            "merge",
            "ready",
            "reopen",
            "review",
        )
    ),
]


@dataclass
class Item:
    id: str
    repo: str  # the checkout the PR was queued from
    number: int
    title: str = ""
    run_checks: bool = False
    provider: str | None = None
    state: str = "queued"
    note: str | None = None
    changed_at: float = 0.0
    key: str | None = None  # the first pass's review job
    folder: str | None = None  # the PR's throwaway copy
    desk: str | None = None  # the second opinion's own worktree
    session: str | None = None
    delivered: bool = False


_items: list[Item] = []
_running: set[str] = set()
_loaded = False
_timer: threading.Timer | None = None
_lock = threading.RLock()


def _file() -> Path:
    return review.CONFIG_DIR / "reviews" / "queue.json"


def _desks() -> Path:
    return review.CONFIG_DIR / "reviews" / ".desks"


def _save() -> None:
    try:
        path = _file()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps([asdict(i) for i in _items]))
        tmp.replace(path)
    except OSError:
        logger.warning("could not save the PR queue", exc_info=True)


def _load() -> None:
    """Read the queue once per process."""
    global _loaded
    with _lock:
        if _loaded:
            return
        _loaded = True
        try:
            _items[:] = [Item(**d) for d in json.loads(_file().read_text())]
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError):
            logger.warning("could not read the PR queue", exc_info=True)


def _set(item: Item, state: str, note: str | None = None) -> None:
    with _lock:
        item.state, item.note, item.changed_at = state, note, time.time()
        _save()


def _gone(item: Item) -> bool:
    with _lock:
        return item not in _items


def _repo(workdir: str) -> str:
    """The repo a session's folder queues for: itself, or for a second-opinion session the
    repo its PR was queued from, so its own PRs tab shows the same queue."""
    path = str(Path(workdir).resolve())
    return next((i.repo for i in _items if i.desk and _same(i.desk, path)), path)


_keys: dict[str, str] = {}


def _key(path: str) -> str:
    """The repo behind a folder, the same for all its worktrees (review_prs._repo_key), so a
    PR queued from one worktree shows in the PRs tab of every other. Asked of git once per
    folder: rows() is polled while something moves."""
    if path in _keys:
        return _keys[path]
    key = review_prs._repo_key(path)
    if key:  # a failed look is tried again next time, not kept
        _keys[path] = key
    return key or path


def repo_of(workdir: str) -> str:
    _load()
    with _lock:
        return _repo(workdir)


def _same(a: str, b: str) -> bool:
    return str(Path(a).resolve()) == b


def _find(repo: str, number: int) -> Item | None:
    key = _key(_repo(repo))
    return next((i for i in _items if _key(i.repo) == key and i.number == number), None)


def holds(folder: str) -> bool:
    """Whether a PR's copy belongs to a queued row, so nothing else may remove it."""
    _load()
    with _lock:
        return any(i.folder == folder for i in _items)


def running() -> bool:
    with _lock:
        return bool(_running)


def rows(repo: str) -> list[dict]:
    """The queue for one repo, every worktree of it, oldest first, as the PRs tab shows it.
    Reads no gh or tmux, and git only once per folder (_key), so it is cheap to ask for
    while something runs."""
    _load()
    with _lock:
        where = _key(_repo(repo))
        for item in _items:
            _settle(item)
        return [
            {
                "number": i.number,
                "title": i.title,
                "state": i.state,
                "note": i.note,
                "session": i.session if i.state != "queued" else None,
            }
            for i in _items
            if _key(i.repo) == where
        ]


def _settle(item: Item) -> None:
    """A row left waiting on the user whose session has since given its answer."""
    if item.state in ("asking", "failed") or (item.state == "ready" and item.note):
        job = review.get(item.key) if item.key else None
        if job and job.state == "answered":
            _set(item, "ready")


def add(repo: str, prs: list[dict], provider: str | None = None) -> str | None:
    """Queue PRs (``number``, ``title``, ``run_checks``). Ones already there are left
    alone. Returns what did not fit, in words, or None."""
    _load()
    left_out = []
    with _lock:
        repo = _repo(repo)
        for pr in prs:
            if _find(repo, pr["number"]):
                continue
            if len(_items) >= MAX_OPEN:
                left_out.append(f"#{pr['number']}")
                continue
            _items.append(
                Item(
                    id=uuid.uuid4().hex[:8],
                    repo=repo,
                    number=pr["number"],
                    title=pr.get("title") or "",
                    run_checks=bool(pr.get("run_checks")),
                    provider=provider,
                    changed_at=time.time(),
                )
            )
        _save()
    _pump()
    if not left_out:
        return None
    return (
        f"Not queued: {', '.join(left_out)}. The queue holds {MAX_OPEN} at most, across all "
        "repos; press Done on finished ones first."
    )


def retry(repo: str, number: int) -> None:
    _load()
    with _lock:
        item = _find(repo, number)
        if item:
            _settle(item)  # carried on by hand, it may have answered since the page last looked
        if not item or item.state != "failed" or item.id in _running:
            raise review.ReviewError(f"#{number} has nothing to retry")
        _set(item, "queued")
    _pump()


def finish(repo: str, number: int) -> None:
    """Take a PR off the queue: its session closes and its copies go. The saved review and
    the review log stay."""
    _load()
    with _lock:
        item = _find(repo, number)
        if not item:
            return
        if item.state == "first_pass":
            raise review.ReviewError(f"#{number}'s first pass is still running; wait for it")
        _items.remove(item)
        _save()
        busy = item.id in _running
    if busy:
        return  # its thread is still making or watching things: it sees this and tidies up
    _clean(item)
    _pump()


# Starting work


def _short_of_memory() -> str | None:
    try:
        text = Path("/proc/meminfo").read_text()
    except OSError:
        return None
    m = re.search(r"^MemAvailable:\s+(\d+) kB", text, re.MULTILINE)
    free = int(m.group(1)) // 1024 if m else MIN_FREE_MB
    if free >= MIN_FREE_MB:
        return None
    return f"waiting for memory: {free} MB free, needs {MIN_FREE_MB}"


def _pump() -> None:
    """Start queued PRs while there is room, and set the next look at the queue."""
    global _timer
    with _lock:
        waiting = [i for i in _items if i.state == "queued"]
        held = None
        while waiting and len(_running) < MAX_RUNNING:
            held = _short_of_memory()
            if held:
                break
            item = waiting.pop(0)
            _set(item, "first_pass")
            _start(item, _work)
        for item in waiting:
            item.note = held
        _save()
        if _timer:
            _timer.cancel()
            _timer = None
        if _items:
            _timer = threading.Timer(HELD_RETRY_SECONDS if held else SWEEP_SECONDS, _tick)
            _timer.daemon = True
            _timer.start()


def _start(item: Item, work) -> None:
    _running.add(item.id)
    threading.Thread(
        target=_run, args=(item, work), daemon=True, name=f"pr-queue-{item.number}"
    ).start()


def _run(item: Item, work) -> None:
    try:
        work(item)
    except Exception as e:
        if not isinstance(e, review.ReviewError):
            logger.warning("queued review of PR #%s failed", item.number, exc_info=True)
        if not _gone(item):
            _set(item, "failed", (str(getattr(e, "detail", "") or e) or type(e).__name__)[:300])
    finally:
        with _lock:
            _running.discard(item.id)
        if _gone(item):  # finished while this was still starting its session
            _clean_quietly(item)
        _pump()


def _tick() -> None:
    try:
        _sweep()
    except Exception:
        logger.warning("PR queue clean-up failed", exc_info=True)
    _pump()


def _sweep() -> None:
    """Drop rows nobody came back to: failed ones after a day, finished ones after three
    days without activity in their session."""
    now = time.time()
    with _lock:
        for item in _items:
            _settle(item)
        old = [
            i
            for i in _items
            if i.id not in _running
            and (
                (i.state == "failed" and now - _last_touched(i) > FAILED_KEEP_SECONDS)
                or (i.state in ("ready", "asking") and now - _last_touched(i) > READY_KEEP_SECONDS)
            )
        ]
        for item in old:
            _items.remove(item)
        _save()
    for item in old:
        logger.info("PR queue: closing #%s, untouched for days", item.number)
        _clean_quietly(item)


def _last_touched(item: Item) -> float:
    """When anything last happened to the row or in its session: from Claude's hooks, and
    from tmux, which also knows on a machine without them."""
    from lumbergh import last_reply

    at = last_reply.last_activity(item.session) if item.session else None
    try:
        hooked = datetime.fromisoformat(at).timestamp() if at else 0.0
    except ValueError:
        hooked = 0.0
    return max(item.changed_at, hooked, _tmux_activity(item.session) if item.session else 0.0)


def _tmux_activity(name: str) -> float:
    r = subprocess.run(
        [TMUX_CMD, "display-message", "-p", "-t", _exact(name), "#{session_activity}"],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    said = r.stdout.strip()
    return float(said) if r.returncode == 0 and said.isdigit() else 0.0


def _exact(name: str) -> str:
    """The session of exactly this name. By itself tmux takes a name that is gone for any
    other that begins like it."""
    return f"={name}:"


def resume() -> None:
    """At server start: carry on with what is queued or still answering, and say what was
    cut off."""
    _load()
    with _lock:
        for item in _items:
            if item.state == "first_pass":
                _set(item, "failed", "Lumbergh restarted during the first pass")
            elif item.state == "opinion":
                if (
                    item.delivered
                    and item.session
                    and _alive(item.session)
                    and _started_here(item.session, item.desk)
                ):
                    _start(item, _watch)
                else:
                    _set(item, "failed", "Lumbergh restarted before the second opinion was done")
    _clear_lost()
    if _items:
        _tick()


def _clear_lost() -> None:
    """Sessions of rows that are gone: cancelled just before Lumbergh stopped, say. Only this
    Lumbergh's own: the dev sandbox reads a copy of prod's session list."""
    from lumbergh.routers import sessions

    with _lock:
        kept = {i.desk for i in _items}
    for name, meta in sessions.get_stored_sessions().items():
        desk = meta.get("workdir") or ""
        if meta.get("type") != "pr_review" or desk in kept or Path(desk).parent != _desks():
            continue
        logger.info("PR queue: closing %s, whose row is gone", name)
        repo = meta.get("worktree_parent_repo") or ""
        _clean_quietly(Item(id="", repo=repo, number=0, session=name, desk=desk))


# One PR's two steps


def _launch_command(item: Item) -> str:
    from lumbergh.providers import get_launch_command
    from lumbergh.routers.settings import get_settings

    return guarded(
        get_launch_command(item.provider, get_settings().get("defaultAgent"), fresh=True)
    )


def guarded(launch: str) -> str:
    """The launch command of a second-opinion session, with its guard: also when its Claude is
    started again later, because the conversation it resumes still holds the PR's text."""
    if not re.match(r"claude\b", launch):
        raise review.ReviewError(
            "the queue's second opinion works with Claude Code only: it cannot hold another "
            "agent back from GitHub"
        )
    return re.sub(
        r"(^|\|\| )claude\b", lambda m: f"{m[0]} --settings {shlex.quote(_guard_file())}", launch
    )


def _guard_file() -> str:
    """The guard as a Claude settings file, written anew each time: it names this install."""
    guard = [sys.executable, "-I", str(Path(__file__).parent / "hooks" / "pr_opinion_guard.py")]
    # 2 is the only exit that stops a call: a guard that cannot run lets nothing through.
    or_else = '{ echo "Lumbergh\'s PR queue: its guard could not run" >&2; exit 2; }'
    hook = {"type": "command", "command": f"{shlex.join(guard)} || {or_else}", "timeout": 30}
    # What it was sent to read lies outside its folder, where Claude would ask each time.
    reads = [f"Read(/{folder}/**)" for folder in (_file().parent, review_prs.checkout_root())]
    settings = {
        "permissions": {"ask": ASK_FIRST, "allow": reads},
        "hooks": {"PreToolUse": [{"matcher": "*", "hooks": [hook]}]},
        "disableAllHooks": False,
    }
    path = _file().with_name("queue-guard.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{uuid.uuid4().hex}.tmp")
    tmp.write_text(json.dumps(settings, indent=1))
    tmp.replace(path)
    return str(path)


def _work(item: Item) -> None:
    _launch_command(item)  # says no before the first pass is paid for
    if item.session or item.desk:
        _close_session(item)  # a retry starts its second opinion over
    if not _first_pass_done(item):
        _first_pass(item)
    if _gone(item):
        return
    _second_opinion(item)
    if not _gone(item):
        _watch(item)


def _first_pass_done(item: Item) -> bool:
    """A retry keeps a finished first pass, unless the PR has new commits since."""
    job = review.get(item.key) if item.key else None
    if not (job and job.state in ("ready", "sent") and job.path and item.folder):
        return False
    if not (Path(job.path).is_file() and Path(item.folder).is_dir()):
        return False
    now = review_prs.head_now(item.repo, item.number)
    return now is None or now == job.head


def _first_pass(item: Item) -> None:
    if item.folder:
        review_prs.remove_checkout(item.folder)
    key, job = review_prs.start_review(
        item.repo,
        item.number,
        f"queue:{item.id}",
        run_checks=item.run_checks,
        tag=f"-q{item.id}",
        queued=True,
    )
    with _lock:
        item.key, item.folder = key, job.folder
        _save()
    while job.state == "running":
        time.sleep(min(1.0, POLL_SECONDS))
    if job.state != "ready":
        raise review.ReviewError(f"first pass: {job.error or job.state}")


def _second_opinion(item: Item) -> None:
    """A new session for this PR, with the hand-back line typed into it."""
    _set(item, "opinion")
    job = review.get(item.key or "")
    if not job or not job.path:
        raise review.ReviewError("the first pass's review is missing")
    review.mark(item.key or "", "ready")
    with _lock:
        item.delivered = False
        item.desk = str(_desks() / f"{Path(item.repo).name}-pr{item.number}-{item.id}")
        _save()
    _make_desk(item.repo, Path(item.desk))
    name = _open_session(item)
    line = review.handback_prompt(job.path, pr=job.pr, folder=job.folder)
    job.sent_to, job.sent_mode = name, review.mode_of(line)
    review.mark(item.key or "", "sent", by_hand=False, queued=True)
    why = _deliver(item, name, line)
    if why:
        review.mark(item.key or "", "ready")
        raise review.ReviewError(f"second opinion: {why}")
    with _lock:
        item.delivered = True
        _save()


def _watch(item: Item) -> None:
    """Until the session has answered, stopped on a question, or gone."""
    deadline = time.monotonic() + ANSWER_TIMEOUT
    state, since = None, time.monotonic()
    while not _gone(item):
        job = review.get(item.key or "")
        if job and job.state == "answered":
            _set(item, "ready")
            return
        name = item.session or ""
        if not _alive(name):
            raise review.ReviewError("second opinion: its session closed before it answered")
        now = _state(name)
        if now is not state:
            state, since = now, time.monotonic()
        still = time.monotonic() - since
        if state is SessionState.ERROR and still >= ASKING_SETTLE:
            raise review.ReviewError("second opinion: Claude stopped in its session")
        if state is SessionState.BLOCKED and still >= ASKING_SETTLE:
            _set(item, "asking", "its session stopped on a question; open it")
            return
        if state is SessionState.IDLE and still >= IDLE_SETTLE:
            # No hook on this machine, or an answer without the lines we record.
            _set(item, "ready", "done, but its answer was not recorded in the review log")
            return
        if time.monotonic() > deadline:
            _out_of_time(item, name)
            return
        time.sleep(POLL_SECONDS)


def _out_of_time(item: Item, name: str) -> None:
    """Stop a second opinion that goes on and on before its place goes to the next PR: otherwise
    the whole queue could end up working, and costing, at once. Its session stays, to be read,
    carried on by hand, or left for a Retry; so does the first pass."""
    for tried in range(STOP_TRIES):
        if _gone(item):
            return
        # Once in any case: between two steps it looks idle for a moment and would go on.
        if tried and _state(name) is not SessionState.WORKING:
            break
        if not _started_here(name, item.desk):
            raise review.ReviewError("second opinion: its session closed before it answered")
        _interrupt(name)
        until = time.monotonic() + STOP_SECONDS
        while time.monotonic() < until and _state(name) is SessionState.WORKING:
            time.sleep(min(0.5, POLL_SECONDS))
    else:
        if _state(name) is SessionState.WORKING and not _gone(item):
            _end_claude(item, name)
    raise review.ReviewError(
        f"the second opinion ran out of time ({ANSWER_TIMEOUT // 60} minutes) and was stopped. The "
        "first pass is saved. Open it to see how far it got, or Retry"
    )


def _end_claude(item: Item, name: str) -> None:
    """End the Claude in this row's own session and leave the session, with all it printed."""
    from lumbergh.routers import sessions

    if _started_here(name, item.desk):
        sessions._kill_pane_children(sessions._get_pane_pid(_exact(name)))


def _interrupt(name: str) -> None:
    from lumbergh import tmux_pty

    tmux_pty.send_key(_exact(name), "Escape")


def _make_desk(repo: str, desk: Path) -> None:
    """The second opinion's working folder: a worktree of the repo, on no branch, at the
    commit its checkout is on. A worktree, not a clone: Claude trusts it as it does the repo,
    where a clone would stop at its "Trust this folder?" question."""
    git = review_prs._git
    desk.parent.mkdir(parents=True, exist_ok=True)
    _remove_desk(repo, str(desk))
    head = git(repo, "rev-parse", "HEAD")
    # Forced twice: an attempt cut off halfway can leave git believing the folder is there, locked.
    git(repo, "worktree", "add", "--force", "--force", "--quiet", "--detach", str(desk), head)
    # The user's own settings for this repo, which git does not carry.
    for rel in (".claude/settings.local.json", "CLAUDE.local.md"):
        src, dst = Path(repo) / rel, desk / rel
        if src.is_file() and not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)


def _remove_desk(repo: str, desk: str | None) -> None:
    """Take a desk away, only ever one directly under _desks()."""
    if not desk or Path(desk).resolve().parent != _desks().resolve() or not Path(desk).exists():
        return
    try:
        review_prs._git(repo, "worktree", "remove", "--force", "--force", desk)
    except (review.ReviewError, OSError, subprocess.SubprocessError):
        shutil.rmtree(desk, ignore_errors=True)  # its repo is gone, or git no longer knows it


def _open_session(item: Item) -> str:
    from tinydb import Query

    from lumbergh.routers import sessions

    launch = _launch_command(item)
    live = set(sessions.get_live_sessions())
    repo = re.sub(r"[^a-zA-Z0-9_-]", "-", Path(item.repo).name).strip("-") or "repo"
    base = f"{repo}-pr{item.number}"
    with _lock:  # two PRs of the same number, from repos of the same name, may get here at once
        taken = live | set(sessions.get_stored_sessions())
        name = next(n for n in (base, *(f"{base}-{k}" for k in range(2, 1000))) if n not in taken)
        # Recorded first, so a failure or a restart from here on still knows what to close.
        sessions.sessions_table.upsert(
            {
                "name": name,
                "workdir": item.desk,
                "description": f"PR #{item.number}: {item.title}".rstrip(": "),
                "type": "pr_review",
                "agent_provider": item.provider,
                "worktree_parent_repo": item.repo,
            },
            Query().name == name,
        )
        item.session = name
        _save()
    try:
        sessions.create_tmux_session(name, Path(item.desk or ""), launch_command=launch)
    except (RuntimeError, OSError) as e:
        raise review.ReviewError(f"second opinion: could not open a session: {e}") from e
    return name


class _GoneError(review.ReviewError):
    """The row was taken off the queue while its session was starting."""


def _deliver(item: Item, name: str, line: str) -> str | None:
    """Type the hand-back once Claude is ready; why not, if it did not land. Every look and
    every key goes to the session of exactly this name, and only while the row is there:
    cancelled meanwhile, the line must not end up in a session that is called something like it."""
    from lumbergh import tmux_pty
    from lumbergh.idle_monitor import idle_monitor
    from lumbergh.spawn_delivery import deliver_when_ready

    target = _exact(name)

    def here() -> str:
        if _gone(item):
            raise _GoneError("cancelled")
        return target

    result = deliver_when_ready(
        name,
        line,
        capture=lambda _ref: tmux_pty.capture_pane_text(here()),
        send=lambda _ref, text: tmux_pty.send_text(here(), text),
        press=lambda _ref, key: tmux_pty.send_key(here(), key),
        ready_timeout=READY_TIMEOUT,
    )
    if not result.delivered:
        if "trust this folder" in (tmux_pty.capture_pane_text(here()) or "").lower():
            return "Claude asks whether to trust the folder; open it, say yes, then Retry"
        return result.reason
    idle_monitor.note_input(name)
    usage.session_sent(name, "script")
    return None


def _alive(name: str) -> bool:
    from lumbergh.idle_monitor import idle_monitor
    from lumbergh.routers.sessions import get_live_sessions

    return name in idle_monitor.live_targets() or name in get_live_sessions()


def _started_here(name: str, desk: str | None) -> bool:
    """Whether the live session of this name was started in this row's desk, a folder no other
    row and no other Lumbergh uses. A name alone can be taken by somebody else meanwhile."""
    r = subprocess.run(
        [TMUX_CMD, "display-message", "-p", "-t", _exact(name), "#{session_path}"],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    where = r.stdout.strip()
    if r.returncode != 0 or not where or not desk:
        return False
    return _same(where, str(Path(desk).resolve()))


def _state(name: str) -> SessionState:
    from lumbergh.idle_monitor import idle_monitor

    return idle_monitor.get_state(name)


def _close_session(item: Item) -> None:
    """Close the row's session, if the name still means the one this row opened."""
    from tinydb import Query

    from lumbergh.routers import sessions

    if item.session:
        meta = sessions.get_stored_sessions().get(item.session) or {}
        if meta.get("type") == "pr_review" and meta.get("workdir") == item.desk:
            if _alive(item.session) and not _started_here(item.session, item.desk):
                sessions.sessions_table.remove(Query().name == item.session)  # only our record
            else:
                sessions.delete_session(item.session)
    _remove_desk(item.repo, item.desk)
    with _lock:
        item.session = item.desk = None
        item.delivered = False
        _save()


def _clean(item: Item) -> None:
    """Everything a row left behind, except its saved review."""
    try:
        _close_session(item)
    except Exception:
        logger.warning("could not close the session of PR #%s", item.number, exc_info=True)
        raise review.ReviewError(
            f"could not close {item.session}; close it from the session list"
        ) from None
    finally:
        review_prs.remove_checkout(item.folder)
        job = review.get(item.key) if item.key else None
        if job and job.state not in ("running", "answered"):
            review.mark(item.key or "", "dismissed")


def _clean_quietly(item: Item) -> None:
    """_clean where nobody is waiting to be told (it has logged why)."""
    with contextlib.suppress(review.ReviewError):
        _clean(item)


def reset() -> None:
    """Forget the queue (tests)."""
    global _loaded, _timer
    with _lock:
        if _timer:
            _timer.cancel()
            _timer = None
        _items.clear()
        _running.clear()
        _keys.clear()
        _loaded = False
