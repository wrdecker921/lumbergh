"""A PR merged on GitHub ships by itself (QUA-328, Billy's choice of 2026-12-27).

On the machine that ships, when it is turned on, Lumbergh looks at the fork's branch every
few minutes. When the branch is ahead of prod, it ships only if all of this holds:

- the new tip is the merge of a PR on the fork, into that branch, merged by Billy's own
  GitHub account (the account this machine's ``gh`` is signed in as);
- the tip is exactly that merge on top of prod: a merge commit or squash whose parent is
  prod, or the PR's commits rebased onto prod, so nothing else rides along;
- it is a fast-forward from prod, and no package or lock file changes;
- a fresh review of exactly that content passed (``ship_review``): an existing SHIP receipt
  for the tip's tree, or one run now, automatically, at most once per tip.

Then it runs ``local/lb-ship --fork-tip`` detached (it restarts this backend), which does the
same routine as a ship from the chat. Anything else (a direct push, a merge by another
account, a non-fast-forward, a package change, a review that does not say SHIP, a failed
ship) is not shipped and not retried: the page says why and it waits for Billy.

Without the file ``~/.config/lumbergh/ship-on-merge`` it only looks and tells: the page says a
merged PR is waiting and that "ship" in the chat finishes it (no review, no ship, no cost).
With the file it finishes the PR by itself. Silent on a machine without the ship key, and in
a dev sandbox.

``python -m lumbergh.ship_watch --check PROD TIP`` prints the same PR check as JSON, for
``lb-ship --check-pr``.
"""

import asyncio
import json
import logging
import os
import random
import re
import shutil
import subprocess
import time
from pathlib import Path

from lumbergh.constants import CONFIG_DIR, DEV_SANDBOX

logger = logging.getLogger(__name__)

REPO = Path(__file__).resolve().parents[2]
SHIP = REPO / "local" / "lb-ship"
SHIP_KEY = Path.home() / ".config" / "lumbergh" / "ship-signing"
REMOTE = "fork"
BRANCH = "my-local-changes"
PACKAGE_FILES = (
    "backend/uv.lock",
    "backend/pyproject.toml",
    "frontend/package-lock.json",
    "frontend/package.json",
)


def _started_on() -> str | None:
    try:
        return subprocess.run(
            ["git", "-C", str(REPO), "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=10, check=True,
        ).stdout.strip()  # fmt: skip
    except (OSError, subprocess.SubprocessError):
        return None


STARTED_ON = _started_on()  # the commit this backend's code came from
FIRST_DELAY = 120
EVERY = 3 * 60
SPREAD = 30
MAX_TRIES = 5  # GitHub not answering: a few looks, then it waits for Billy
SHIP_GIVES_UP = 2 * 60 * 60  # a ship that never reports back in this long counts as failed
# A result for a tip is final: never retried in a loop.
FINAL = {"shipped", "held", "refused", "failed", "shipping"}


def switch_file() -> Path:
    return CONFIG_DIR / "ship-on-merge"


def state_file() -> Path:
    return CONFIG_DIR / "ship-watch.json"


def log_file() -> Path:
    return CONFIG_DIR / "ship-watch.log"


def mode() -> tuple[str, str]:
    """'ship' (finish a merged PR by itself), 'notify' (look and tell, never ship) or 'off'."""
    if DEV_SANDBOX:
        return "off", "off in a dev sandbox"
    if not SHIP_KEY.exists():
        return "off", "off: only the machine that ships watches for merges"
    if not shutil.which("gh"):
        return "off", "off: gh is not installed"
    if switch_file().exists():
        return "ship", f"ships a merged PR by itself ({switch_file()} exists)"
    return "notify", 'says when a merged PR waits; "ship" in the chat finishes it'


def enabled() -> tuple[bool, str]:
    """Whether a merged PR ships by itself."""
    m, why = mode()
    return m == "ship", why


def read_state() -> dict:
    try:
        data = json.loads(state_file().read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_state(state: dict) -> None:
    path = state_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({**state, "at": time.time()}, indent=1))
    tmp.replace(path)


def mark_seen() -> None:
    s = read_state()
    if s:
        write_state({**s, "seen": True})


def forget() -> None:
    """Billy asked to look at the same tip again (after fixing what stopped it). A HOLD from
    the review of that tip is dropped too, so the review runs again."""
    s = read_state()
    tip = s.get("tip")
    if s.get("state") == "held" and isinstance(tip, str) and re.fullmatch(r"[0-9a-f]{40}", tip):
        from lumbergh import ship_review

        try:
            tree = ship_review.tree_of(tip)
            if ship_review.receipt(tree) == "HOLD":
                (ship_review.receipts_dir() / tree).unlink()
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        state_file().unlink()
    except FileNotFoundError:
        pass


def status() -> dict:
    m, why = mode()
    return {"enabled": m != "off", "mode": m, "why": why, **read_state()}


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(REPO), *args], capture_output=True, text=True, timeout=60, check=True
    ).stdout.strip()


def _gh_json(path: str):
    r = subprocess.run(["gh", "api", path], capture_output=True, text=True, timeout=60, check=True)
    return json.loads(r.stdout)


def fork_slug() -> str:
    url = _git("remote", "get-url", REMOTE)
    m = re.search(r"github\.com[:/]([^/]+/[^/.]+?)(?:\.git)?/?$", url)
    if not m:
        raise ValueError(f"the {REMOTE} remote is not a GitHub repository")
    return m.group(1)


def owner_login() -> str:
    return str(_gh_json("user")["login"])


def merged_pr(slug: str, tip: str) -> dict | None:
    """The PR on the fork whose merge is exactly ``tip``, or None."""
    for pr in _gh_json(f"repos/{slug}/commits/{tip}/pulls"):
        merged_here = pr.get("merge_commit_sha") == tip and pr.get("merged_at")
        if merged_here and (pr.get("base") or {}).get("ref") == BRANCH:
            return _gh_json(f"repos/{slug}/pulls/{pr['number']}")
    return None


def only_that_merge(prod: str, tip: str, commits: int) -> bool:
    """The tip is that PR's merge on top of prod and nothing else."""
    first_parent = _git("rev-list", "--first-parent", f"{prod}..{tip}").splitlines()
    if len(first_parent) == 1:  # a merge commit or a squash, straight onto prod
        return _git("rev-parse", f"{tip}^1") == prod
    # a rebase merge: the PR's commits, one by one, onto prod
    return len(first_parent) == commits and _git("rev-parse", f"{tip}~{commits}") == prod


def check(prod: str, tip: str) -> dict:
    """Decide what to do with a fork tip ahead of prod (no side effects)."""
    try:
        _git("merge-base", "--is-ancestor", prod, tip)
    except subprocess.CalledProcessError:
        return {"state": "refused", "reason": "the fork's branch is not a fast-forward from prod"}
    try:
        slug = fork_slug()
        pr = merged_pr(slug, tip)
        me = owner_login()
    except (subprocess.SubprocessError, ValueError, KeyError, OSError) as e:
        return {"state": "retrying", "reason": f"could not ask GitHub about it: {e}"}
    if not pr:
        return {"state": "refused", "reason": "the new tip is not the merge of a PR on the fork"}
    number = pr.get("number")
    who = ((pr.get("merged_by") or {}).get("login")) or "?"
    if who != me:
        return {
            "state": "refused",
            "pr": number,
            "reason": f"PR #{number} was merged by {who}, not you",
        }
    if not only_that_merge(prod, tip, int(pr.get("commits") or 0)):
        return {
            "state": "refused",
            "pr": number,
            "reason": f"the fork's branch holds more than PR #{number}'s merge",
        }
    if _git("diff", "--name-only", prod, tip, "--", *PACKAGE_FILES):
        return {"state": "held", "pr": number, "reason": "packages change: ship it by hand"}
    return {"state": "ready", "pr": number, "title": pr.get("title")}


def _fork_tip() -> str:
    _git("fetch", "--quiet", REMOTE, BRANCH)
    return _git("rev-parse", "FETCH_HEAD")


def _subjects(prod: str, tip: str) -> list[str]:
    return _git("log", "--format=%h %s", f"{prod}..{tip}").splitlines()[:20]


def _start_ship(tip: str, pr: int) -> None:
    log = log_file().open("a")
    log.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} ship PR #{pr} at {tip}\n")
    log.flush()
    subprocess.Popen(
        [str(SHIP), "--fork-tip", "--expect", tip, "--pr", str(pr), "--wait-busy", "30"],
        cwd=REPO,
        env={**os.environ, "LUMBERGH_SHIP_CONF": str(CONFIG_DIR)},
        stdin=subprocess.DEVNULL,
        stdout=log,
        stderr=subprocess.STDOUT,
        start_new_session=True,
        close_fds=True,
    )


def settle() -> None:
    """A ship that was started either landed or stopped: read its line in the ship log.
    Runs on every check, so a ship that stopped before restarting this backend is seen too."""
    s = read_state()
    if s.get("state") != "shipping":
        return
    for line in reversed(_log_lines()):
        if float(line.get("at") or 0) < float(s.get("started") or 0):
            break
        if line.get("state") == "shipped" and line.get("to") == s.get("tip"):
            write_state({**s, "state": "shipped", "tag": line.get("tag"),
                         "rollback": line.get("rollback"), "detail": line.get("detail"),
                         "seen": False})  # fmt: skip
            return
        ours = line.get("door") == "fork" and line.get("pr") == s.get("pr")
        if line.get("state") == "stopped" and ours:
            write_state({**s, "state": "failed", "reason": line.get("detail"), "seen": False})
            return
    if time.time() - float(s.get("started") or 0) > SHIP_GIVES_UP:
        write_state(
            {**s, "state": "failed", "seen": False,
             "reason": "the ship never reported back (see ship-watch.log)"}
        )  # fmt: skip


def _log_lines() -> list[dict]:
    try:
        raw = (CONFIG_DIR / "ship-log.jsonl").read_text().splitlines()
    except OSError:
        return []
    out = []
    for line in raw[-50:]:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


async def run_once(current_mode: str = "ship") -> None:  # noqa: C901 - one decision, in order
    """One look at the fork. ``current_mode`` 'notify' stops at telling: no review, no ship."""
    prod = await asyncio.to_thread(_git, "rev-parse", "HEAD")
    waited = read_state()
    if waited.get("state") == "waiting" and waited.get("tip"):
        # It shipped (by the word in the chat) once the ship log says so: the notice is done.
        done = next(
            (
                line
                for line in reversed(_log_lines())
                if line.get("state") == "shipped" and line.get("to") == waited["tip"]
            ),
            None,
        )
        if done:
            write_state({**waited, "state": "shipped", "tag": done.get("tag"), "seen": True})
    tip = await asyncio.to_thread(_fork_tip)
    if tip == prod:
        return
    try:
        await asyncio.to_thread(_git, "merge-base", "--is-ancestor", tip, prod)
        return  # prod is ahead: a chat ship not pushed yet
    except subprocess.CalledProcessError:
        pass
    old = read_state()
    same = old.get("tip") == tip
    if same and old.get("state") in FINAL:
        return
    if same and old.get("state") == "waiting" and current_mode == "notify":
        return  # already told
    base = {"tip": tip, "from": prod, "seen": False}
    if same and old.get("state") == "reviewing":
        # A review of this tip started and never finished (the backend restarted): no second
        # paid review by itself.
        write_state({**old, "state": "held", "reason": "the fresh review did not finish",
                     "seen": False})  # fmt: skip
        return
    decision = await asyncio.to_thread(check, prod, tip)
    if decision["state"] == "retrying":
        tries = int(old.get("tries") or 0) + 1 if same else 1
        if tries >= MAX_TRIES:
            write_state({**base, **decision, "state": "failed"})
        else:
            write_state({**base, **decision, "tries": tries, "seen": True})
        return
    if decision["state"] != "ready":
        write_state({**base, **decision})
        return
    pr = int(decision["pr"])
    base = {**base, "pr": pr, "title": decision.get("title"),
            "subjects": await asyncio.to_thread(_subjects, prod, tip)}  # fmt: skip
    if current_mode != "ship":
        write_state({**base, "state": "waiting"})
        return
    from lumbergh import ship_review

    tree = await asyncio.to_thread(ship_review.tree_of, tip)
    verdict = ship_review.receipt(tree, prod)
    if verdict is None:
        write_state({**base, "state": "reviewing", "seen": True})
        verdict, _text, _cost = await asyncio.to_thread(ship_review.review, prod, tip)
    if verdict != "SHIP":
        write_state({**base, "state": "held", "reason": "the fresh review did not say SHIP"})
        return
    write_state({**base, "state": "shipping", "started": time.time(), "seen": True})
    await asyncio.to_thread(_start_ship, tip, pr)


async def loop() -> None:
    try:
        settle()
    except Exception:
        logger.warning("ship watch settle failed", exc_info=True)
    await asyncio.sleep(FIRST_DELAY + random.uniform(0, SPREAD))  # noqa: S311 - spread only
    while True:
        current, _why = mode()
        if current != "off":
            try:
                settle()
                await run_once(current)
            except Exception:
                logger.warning("ship watch check failed", exc_info=True)
        await asyncio.sleep(EVERY + random.uniform(-SPREAD, SPREAD))  # noqa: S311


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="The merged-PR check, as JSON")
    ap.add_argument("--check", nargs=2, metavar=("PROD", "TIP"), required=True)
    args = ap.parse_args(argv)
    decision = check(*args.check)
    print(json.dumps(decision))
    return 0 if decision["state"] == "ready" else 1


if __name__ == "__main__":
    raise SystemExit(main())
