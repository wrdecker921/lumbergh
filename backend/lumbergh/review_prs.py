"""The pull-request inbox of a session's repo: its open PRs, the ones waiting on you
first, each reviewable locally without touching the session's own checkout.

"Waiting on you" is GitHub's own ``review-requested:@me`` search. Per GitHub's docs it
matches PRs where you are requested for review, including when "a team that is
requested for review" has you in it (which is what a CODEOWNERS request becomes), and
"Requested reviewers are no longer listed in the search results after they review a pull
request" - so a PR you already reviewed drops out by itself.

A PR is reviewed in a throwaway checkout: ``git fetch origin pull/<n>/head`` in the
session's repo (objects only - no branch, no worktree, the checkout untouched), then a
``git clone --shared`` of the repo detached at that commit, under Lumbergh's data
folder. Lumbergh removes it when the review is dismissed or answered, when a newer PR
review from the same row replaces it, and drops any that outlive a day.

Read-only on GitHub throughout: gh only lists and views. Never comments, approves,
requests changes, merges, edits or pushes.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import time
from pathlib import Path

from lumbergh import review, review_pr

logger = logging.getLogger(__name__)

GH_TIMEOUT = 15
LIST_LIMIT = 100
CACHE_SECONDS = 60
MAX_AGE_SECONDS = 24 * 3600
FIELDS = "number,title,author,createdAt,updatedAt,isDraft,headRefName,baseRefName,body,url"
LIST_FIELDS = FIELDS + ",reviewDecision,latestReviews,reviewRequests,additions,deletions"
WAITING_QUERY = "review-requested:@me"
# Per GitHub's docs, review-involves matches a PR "whether they were asked to review
# directly, are on a team that was asked, or have already reviewed", and unlike
# review-requested it keeps them after the review.
INVOLVED_QUERY = "review-involves:@me"
# reviewDecision is empty on a repo that requires no reviews (no branch protection):
# there, a review is the end of it, as GitHub's review-requested already treats it.
NOT_YET_MERGEABLE = frozenset({"REVIEW_REQUIRED", "CHANGES_REQUESTED"})
MY_REVIEW = {
    "APPROVED": "you approved; not approved to merge yet",
    "CHANGES_REQUESTED": "you requested changes",
    "COMMENTED": "you commented; not approved to merge yet",
}

_cache: dict[str, tuple[float, dict]] = {}


def checkout_root() -> Path:
    from lumbergh.constants import CONFIG_DIR

    return CONFIG_DIR / "pr-checkouts"


_TOKEN = re.compile(r"\b(gh[opsur]_|github_pat_)[A-Za-z0-9_]+")


class GhError:
    """Why a gh call gave nothing: falsy, and never a list or dict, so callers that only
    want data treat it as a failure; the inbox shows ``reason``."""

    def __init__(self, reason: str):
        self.reason = reason

    def __bool__(self) -> bool:
        return False


def _gh_binary() -> str | None:
    from lumbergh import tools

    return tools.find("gh")


def _gh_json(workdir: str, args: list[str]):
    """Run a read-only ``gh`` command in ``workdir``: its JSON, or a GhError saying why
    not (never a token: anything token-shaped is masked)."""
    gh = _gh_binary()
    if not gh:
        return GhError(
            "gh was not found by Lumbergh (it runs in the background, with a smaller PATH "
            "than your terminal, and gh is not in the usual places)"
        )
    try:
        r = subprocess.run(
            [gh, *args],
            cwd=workdir,
            capture_output=True,
            text=True,
            timeout=GH_TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return GhError(f"gh did not answer within {GH_TIMEOUT}s (offline?)")
    except (OSError, subprocess.SubprocessError) as e:
        return GhError(f"gh could not run: {e}")
    if r.returncode != 0:
        first = next((ln.strip() for ln in r.stderr.splitlines() if ln.strip()), "")
        first = _TOKEN.sub("[token]", first)[:300]
        return GhError(f"gh: {first}" if first else f"gh exited {r.returncode}")
    try:
        return json.loads(r.stdout)
    except ValueError:
        return GhError("gh gave an answer that was not JSON")


def _git(cwd: str | Path, *args: str, timeout: int = 60) -> str:
    r = subprocess.run(
        ["git", "-C", str(cwd), *args], capture_output=True, text=True, timeout=timeout, check=False
    )
    if r.returncode != 0:
        raise review.ReviewError(f"git {' '.join(args[:2])} failed: {r.stderr.strip()[:300]}")
    return r.stdout.strip()


def _row(pr: dict, branch: str | None) -> dict:
    return {
        "number": pr.get("number"),
        "title": str(pr.get("title") or ""),
        "author": str((pr.get("author") or {}).get("login") or ""),
        "createdAt": pr.get("createdAt"),
        "updatedAt": pr.get("updatedAt"),
        "draft": bool(pr.get("isDraft")),
        "head": str(pr.get("headRefName") or ""),
        "base": str(pr.get("baseRefName") or ""),
        "url": str(pr.get("url") or ""),
        # The PR of the branch this session is on: its own work, reviewed as today.
        "own": bool(branch) and pr.get("headRefName") == branch,
        "approved": pr.get("reviewDecision") == "APPROVED",
        "additions": int(pr.get("additions") or 0),
        "deletions": int(pr.get("deletions") or 0),
        # Why the row is in its group, in a word or two (the PRs tab shows it).
        "tag": "",
    }


def _mark_mine(row: dict, me: str | None) -> dict:
    """Your own PR: its checks default on (your code, not a teammate's)."""
    return {**row, "mine": bool(me) and row["author"] == me}


def _numbers(workdir: str, query: str) -> set:
    found = _gh_json(
        workdir,
        [
            "pr",
            "list",
            "--state",
            "open",
            "--search",
            query,
            "--limit",
            str(LIST_LIMIT),
            "--json",
            "number",
        ],
    )
    return {p.get("number") for p in found} if isinstance(found, list) else set()


_me: list[str] = []


def _login(workdir: str) -> str | None:
    """The signed-in gh account's login (asked once)."""
    if not _me:
        user = _gh_json(workdir, ["api", "user"])
        if isinstance(user, dict) and user.get("login"):
            _me.append(str(user["login"]))
    return _me[0] if _me else None


_teams: list[set[str]] = []


def _my_teams(workdir: str) -> set[str]:
    """Names the signed-in account's teams go by (slug, name, org/slug), lower case;
    asked once. Needs gh's read:org scope; without it, no teams."""
    if not _teams:
        found: set[str] = set()
        data = _gh_json(workdir, ["api", "user/teams", "--paginate"])
        for t in data if isinstance(data, list) else []:
            if not isinstance(t, dict) or not t.get("slug"):
                continue
            org = str((t.get("organization") or {}).get("login") or "")
            slug = str(t["slug"])
            found |= {slug.lower(), str(t.get("name") or "").lower(), f"{org}/{slug}".lower()}
        found.discard("")
        _teams.append(found)
    return _teams[0]


def _asked_via_team(pr: dict, teams: set[str]) -> bool:
    """A review on this PR was requested of a team the account is in."""
    for req in pr.get("reviewRequests") or []:
        if not isinstance(req, dict) or req.get("__typename") != "Team":
            continue
        names = {str(req.get(k) or "").lower() for k in ("slug", "name", "login")}
        if names & teams:
            return True
    return False


def _asked_directly(pr: dict, me: str | None) -> bool:
    return bool(me) and any(
        isinstance(r, dict) and r.get("__typename") == "User" and r.get("login") == me
        for r in pr.get("reviewRequests") or []
    )


def _my_review(pr: dict, me: str | None) -> str:
    states = [
        r.get("state")
        for r in pr.get("latestReviews") or []
        if me and (r.get("author") or {}).get("login") == me
    ]
    return MY_REVIEW.get(states[-1] if states else "", "you reviewed; not approved to merge yet")


def inbox(workdir: str, refresh: bool = False) -> dict:
    """{available, waiting, other}: open PRs, those asking for your review first.
    ``refresh`` (the PRs tab's refresh button) asks GitHub again instead of the cache."""
    hit = _cache.get(workdir)
    if hit and not refresh and time.monotonic() - hit[0] < CACHE_SECONDS:
        return hit[1]
    try:
        _git(workdir, "rev-parse", "--git-dir", timeout=10)
    except review.ReviewError:
        result = {
            "available": False,
            "waiting": [],
            "reviewed": [],
            "other": [],
            "reason": "This folder is not a git repository.",
        }
        _cache[workdir] = (time.monotonic(), result)
        return result
    raw = _gh_json(
        workdir,
        ["pr", "list", "--state", "open", "--limit", str(LIST_LIMIT), "--json", LIST_FIELDS],
    )
    prs = raw if isinstance(raw, list) else None
    if prs is None:
        reason = raw.reason if isinstance(raw, GhError) else "gh gave no list of pull requests"
        result = {"available": False, "waiting": [], "reviewed": [], "other": [], "reason": reason}
    else:
        asked = _numbers(workdir, WAITING_QUERY)
        involved = _numbers(workdir, INVOLVED_QUERY)
        me = _login(workdir)
        teams = _my_teams(workdir)
        try:
            branch = _git(workdir, "branch", "--show-current", timeout=10) or None
        except review.ReviewError:
            branch = None
        waiting, reviewed, other = [], [], []
        for p in sorted(prs, key=lambda p: p.get("updatedAt") or "", reverse=True):
            row = _mark_mine(_row(p, branch), me)
            open_for_review = p.get("reviewDecision") in NOT_YET_MERGEABLE
            # GitHub's review-requested search can miss a request made to a team, so
            # the PR's own request list is read too.
            direct = p.get("number") in asked or _asked_directly(p, me)
            via_team = _asked_via_team(p, teams)
            if (direct or via_team) and not row["approved"]:
                waiting.append(
                    {**row, "state": "not reviewed yet", "tag": "" if direct else "team"}
                )
            elif p.get("number") in involved and open_for_review:
                state = _my_review(p, me)
                reviewed.append({**row, "state": state, "tag": state.split(";")[0]})
            else:
                other.append(row)
        other.sort(key=lambda r: r["draft"])  # stable: drafts last, newest first within
        result = {
            "available": True,
            "waiting": waiting,
            "reviewed": reviewed,
            "other": other,
            "reason": None if prs else "No open pull requests.",
        }
    _cache[workdir] = (time.monotonic(), result)
    return result


def _pr(workdir: str, number: int) -> dict:
    data = _gh_json(
        workdir,
        ["pr", "view", str(number), "--json", FIELDS + ",state,statusCheckRollup,headRefOid"],
    )
    if not isinstance(data, dict) or data.get("state") != "OPEN":
        raise review.ReviewError(f"no open pull request #{number} found with gh")
    return data


def remove_checkout(folder: str | None) -> None:
    """Delete a throwaway PR checkout - only ever one under checkout_root()."""
    if not folder:
        return
    path = Path(folder).resolve()
    root = checkout_root().resolve()
    if path.parent == root and path.is_dir():
        shutil.rmtree(path, ignore_errors=True)


def prune(owner: str) -> None:
    """Drop the row's previous PR checkouts, and any checkout older than a day."""
    root = checkout_root()
    if not root.is_dir():
        return
    now = time.time()
    for d in root.iterdir():
        job = review.get(review.folder_key(str(d)))
        # A copy the session may still be reading (review sent, no answer yet) stays.
        mine = job is not None and job.owner == owner and job.state not in ("running", "sent")
        stale = now - d.stat().st_mtime > MAX_AGE_SECONDS and (
            job is None or job.state != "running"
        )
        if mine or stale:
            remove_checkout(str(d))


def prepare(workdir: str, number: int, owner: str) -> tuple[str, dict, str]:
    """Fetch PR ``number`` and make its throwaway checkout: (folder, pr, base_sha)."""
    pr = _pr(workdir, number)
    _git(workdir, "fetch", "--quiet", "origin", f"pull/{number}/head", timeout=120)
    head = _git(workdir, "rev-parse", "FETCH_HEAD")
    base_name = str(pr.get("baseRefName") or "")
    base_sha = None
    for ref in (f"origin/{base_name}", base_name):
        try:
            base_sha = _git(workdir, "merge-base", ref, head)
            break
        except review.ReviewError:
            continue
    if not base_sha:
        raise review.ReviewError(
            f"could not find where PR #{number} left {base_name or 'its base'}"
        )
    prune(owner)
    root = checkout_root()
    root.mkdir(parents=True, exist_ok=True)
    repo = Path(workdir).resolve().name
    folder = root / f"{repo}-pr{number}-{head[:8]}"
    remove_checkout(str(folder))
    _git(
        root,
        "clone",
        "--quiet",
        "--shared",
        "--no-checkout",
        str(Path(workdir).resolve()),
        str(folder),
    )
    _git(folder, "checkout", "--quiet", "--detach", head)
    # The copy has no environment of its own: borrow the checkout's, so its tests can
    # run if asked (nothing installed; the copy's code goes first on the import path).
    from lumbergh import review_checks

    review_checks.borrow_environment(str(folder), str(Path(workdir).resolve()))
    return str(folder), pr, base_sha


_CI_WORDS = {"success": "passed", "failure": "failed", "error": "failed", "neutral": "neutral"}


def ci_summary(pr: dict, head: str) -> str | None:
    """The PR's CI on GitHub (gh's statusCheckRollup) as evidence for the reviewer."""
    rollup = pr.get("statusCheckRollup") or []
    if not isinstance(rollup, list) or not rollup:
        return None
    lines = []
    for item in rollup:
        if not isinstance(item, dict):
            continue
        name = item.get("name") or item.get("context") or "check"
        if item.get("__typename") == "StatusContext" or "state" in item:
            word = str(item.get("state") or "").lower()
        elif str(item.get("status") or "").upper() != "COMPLETED":
            word = str(item.get("status") or "pending").lower().replace("_", " ")
        else:
            word = str(item.get("conclusion") or "").lower()
        lines.append(f"- {name}: {_CI_WORDS.get(word, word or 'unknown')}")
    ci_head = str(pr.get("headRefOid") or "")
    where = (
        head[:8]
        if not ci_head or ci_head == head
        else f"{ci_head[:8]} (not the reviewed {head[:8]})"
    )
    return (
        f"## CI on GitHub for {where}\n\n"
        + "\n".join(lines)
        + "\n\nA local check that contradicts CI on this same commit is an environment "
        "discrepancy, not a code finding: report it under Not checked, naming both results."
    )


_heads: dict[tuple[str, int], tuple[float, str | None]] = {}


def head_now(workdir: str, number: int) -> str | None:
    """The PR's current head commit on GitHub (cached a minute), or None."""
    key = (workdir, number)
    hit = _heads.get(key)
    if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
        return hit[1]
    data = _gh_json(workdir, ["pr", "view", str(number), "--json", "headRefOid"])
    head = (str(data.get("headRefOid") or "") or None) if isinstance(data, dict) else None
    _heads[key] = (time.monotonic(), head)
    return head


def goal(pr: dict) -> str | None:
    return review_pr.goal(
        {
            "number": pr.get("number"),
            "title": str(pr.get("title") or ""),
            "body": str(pr.get("body") or ""),
        }
    )


def reset() -> None:
    """Forget cached inboxes (tests)."""
    _cache.clear()
    _me.clear()
    _teams.clear()
    _heads.clear()
