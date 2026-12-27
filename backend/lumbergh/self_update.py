"""Follow signed ships on a machine that only takes them (the laptop), QUA-325.

When it is turned on, this Lumbergh looks for a newer ship soon after it starts and then
every 30 minutes (with a few minutes' spread). Only this machine asks; nothing listens
for it. A ship counts only when local/lb-ship-verify accepts it: a tag signed with the
ship key this machine trusts (~/.config/lumbergh/ship-signers, placed by hand), at or
ahead of what runs here. Then:

- a changed package or lock file stops it, and the page says so (the 7-day package rule:
  installing is Billy's call);
- otherwise it waits until nothing is busy (no session mid-turn, no review running or
  queued, no gripe being sent) and runs ``local/lb-update --to <that ship>`` on its own, detached,
  so it survives this backend being restarted by it. lb-update rebuilds, restarts and goes
  back to the old commit if the build or the restart fails. tmux sessions are never touched.

Afterwards the page shows what changed and how to go back (``self-update.json``).

Off by default. On: the file ``~/.config/lumbergh/auto-update`` exists, or
LUMBERGH_AUTO_UPDATE=1. LUMBERGH_AUTO_UPDATE=0 wins over the file. Always off on the
machine that ships (it holds the ship key: it moves forward on Billy's word, never by
itself) and in a dev sandbox.
"""

import asyncio
import json
import logging
import os
import random
import subprocess
import time
from pathlib import Path

from lumbergh.constants import CONFIG_DIR, DEV_SANDBOX

logger = logging.getLogger(__name__)

REPO = Path(__file__).resolve().parents[2]
VERIFY = REPO / "local" / "lb-ship-verify"
UPDATE = REPO / "local" / "lb-update"
SHIP_KEY = Path.home() / ".config" / "lumbergh" / "ship-signing"
PACKAGE_FILES = (
    "backend/uv.lock",
    "backend/pyproject.toml",
    "frontend/package-lock.json",
    "frontend/package.json",
)
FIRST_DELAY = 90
EVERY = 30 * 60
SPREAD = 5 * 60
IDLE_POLL = 60
UPDATE_TIMEOUT = 15 * 60


def switch_file() -> Path:
    return CONFIG_DIR / "auto-update"


def skip_file() -> Path:
    """Ships that failed here once: not tried again (a newer ship is)."""
    return CONFIG_DIR / "self-update-skip"


def skipped() -> set[str]:
    try:
        return set(skip_file().read_text().split())
    except OSError:
        return set()


def skip(commit: str) -> None:
    path = skip_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.write(commit + "\n")


def state_file() -> Path:
    return CONFIG_DIR / "self-update.json"


def log_file() -> Path:
    return CONFIG_DIR / "self-update.log"


def enabled() -> tuple[bool, str]:
    """Whether this machine follows ships by itself, and why (shown on the page)."""
    if DEV_SANDBOX:
        return False, "off in a dev sandbox"
    if SHIP_KEY.exists():
        return False, "off: this is the machine that ships"
    env = os.environ.get("LUMBERGH_AUTO_UPDATE", "").strip().lower()
    if env in ("0", "off", "false", "no"):
        return False, "off (LUMBERGH_AUTO_UPDATE=0)"
    if env in ("1", "on", "true", "yes"):
        return True, "on (LUMBERGH_AUTO_UPDATE=1)"
    if switch_file().exists():
        return True, f"on ({switch_file()} exists)"
    return False, f"off (create {switch_file()} to turn it on)"


def read_state() -> dict:
    try:
        return json.loads(state_file().read_text())
    except (OSError, ValueError):
        return {}


def write_state(state: dict) -> None:
    path = state_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({**state, "at": time.time()}, indent=1))
    tmp.replace(path)


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(REPO), *args], capture_output=True, text=True, timeout=30, check=True
    ).stdout.strip()


def head() -> str:
    return _git("rev-parse", "HEAD")


def subjects(frm: str, to: str) -> list[str]:
    out = _git("log", "--format=%h %s", f"{frm}..{to}")
    return out.splitlines()[:30]


def rollback_line(frm: str) -> str:
    """Turn the automatic update off, then put the old commit back and rebuild it."""
    line = (
        f"rm -f {switch_file()}; cd {REPO} && git reset --keep {frm[:12]}"
        " && local/lb-update --no-pull"
    )
    if os.environ.get("LUMBERGH_AUTO_UPDATE", "").strip():
        line = f"{line}   # also remove LUMBERGH_AUTO_UPDATE where Lumbergh starts"
    return line


def check() -> dict:
    """Ask lb-ship-verify for the newest signed ship; say what to do about it."""
    try:
        r = subprocess.run(
            [str(VERIFY)],
            cwd=REPO,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as e:
        return {"state": "refused", "reason": f"the ship check did not run: {e}"}
    reason = (r.stderr.strip().splitlines() or [""])[-1]
    if r.returncode == 4:
        return {"state": "current"}
    if r.returncode == 3:
        return {"state": "not-verified", "reason": reason}
    if r.returncode != 0:
        return {"state": "refused", "reason": reason or f"exit {r.returncode}"}
    target, _, tag = r.stdout.strip().partition(" ")
    now = head()
    if target == now:
        return {"state": "current", "tag": tag}
    if target in skipped():
        return {"state": "skipped", "to": target, "tag": tag}
    changed = _git("diff", "--name-only", now, target, "--", *PACKAGE_FILES).splitlines()
    plan = {"from": now, "to": target, "tag": tag, "subjects": subjects(now, target)}
    if changed:
        return {**plan, "state": "needs-you", "packages": changed}
    return {**plan, "state": "ready"}


def busy_reason(except_session: str | None = None) -> str | None:
    """What is in flight, if anything: a restart now would cut it off. ``except_session``:
    the session asking (it runs the ship itself, so its own turn does not count)."""
    from lumbergh import gripe, review, review_loop, review_queue
    from lumbergh.idle_detector import SessionState
    from lumbergh.idle_monitor import idle_monitor

    working = [
        t
        for t in idle_monitor.live_targets()
        if idle_monitor.get_state(t) is SessionState.WORKING
        and (not except_session or t != except_session)
    ]
    if working:
        return f"{len(working)} session(s) mid-turn"
    if review.busy() or review_queue.running() or review_loop.any_running():
        return "a review is running"
    if gripe.is_sending():
        return "a gripe is being sent"
    return None


def start_update(plan: dict) -> subprocess.Popen:
    """Run lb-update detached: it restarts this very backend."""
    write_state({**plan, "state": "updating", "seen": False})
    log = log_file().open("a")
    log.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} update to {plan.get('tag')}\n")
    log.flush()
    return subprocess.Popen(
        [str(UPDATE), "--to", plan["to"]],
        cwd=REPO,
        stdin=subprocess.DEVNULL,
        stdout=log,
        stderr=subprocess.STDOUT,
        start_new_session=True,
        close_fds=True,
    )


def _log_tail(lines: int = 4) -> list[str]:
    try:
        return log_file().read_text().splitlines()[-lines:]
    except OSError:
        return []


def settle() -> None:
    """At start: an update that was under way either landed or was put back."""
    state = read_state()
    if state.get("state") != "updating":
        return
    now = head()
    if now == state.get("to"):
        write_state({**state, "state": "updated", "rollback": rollback_line(state["from"])})
    elif now == state.get("from"):
        skip(state["to"])
        write_state({**state, "state": "failed", "log": _log_tail()})


def mark_seen() -> None:
    state = read_state()
    if state:
        write_state({**state, "seen": True})


def status() -> dict:
    on, why = enabled()
    return {"enabled": on, "why": why, **read_state()}


async def _wait_until_idle(limit: float) -> bool:
    deadline = time.monotonic() + limit
    while True:
        why = await asyncio.to_thread(busy_reason)
        if why is None:
            return True
        if time.monotonic() >= deadline:
            return False
        await asyncio.sleep(IDLE_POLL)


# Results the page has not shown yet; a later quiet check must not wipe them.
SHOW_ONCE = {"updated", "failed", "needs-you", "refused"}


def _record(plan: dict) -> None:
    """Keep the page's notice: a new result replaces an unseen one only when it matters."""
    old = read_state()
    same = plan["state"] == old.get("state") and plan.get("to") == old.get("to")
    if same and plan.get("reason") == old.get("reason"):
        return  # nothing new: keep whether it was seen
    unseen = old.get("state") in SHOW_ONCE and not old.get("seen")
    if unseen and plan["state"] not in SHOW_ONCE:
        return
    write_state({**plan, "seen": plan["state"] not in SHOW_ONCE})


async def run_once() -> None:
    plan = await asyncio.to_thread(check)
    if plan["state"] != "ready":
        _record(plan)
        return
    if not await _wait_until_idle(EVERY - IDLE_POLL):
        _record({**plan, "state": "waiting", "reason": "busy"})
        return
    proc = await asyncio.to_thread(start_update, plan)
    # Normally lb-update restarts this backend and settle() reads the result. If it
    # stops before the restart (a failed build is put back), say so here.
    try:
        code = await asyncio.to_thread(proc.wait, UPDATE_TIMEOUT)
    except subprocess.TimeoutExpired:
        return
    if code != 0 and head() == plan["from"]:
        skip(plan["to"])
        write_state({**plan, "state": "failed", "log": _log_tail(), "seen": False})


async def loop() -> None:
    settle()
    await asyncio.sleep(FIRST_DELAY + random.uniform(0, 30))  # noqa: S311 - spread only
    while True:
        on, _why = enabled()
        if on:
            try:
                await run_once()
            except Exception:
                logger.warning("self-update check failed", exc_info=True)
        await asyncio.sleep(EVERY + random.uniform(-SPREAD, SPREAD))  # noqa: S311
