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
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from lumbergh import auto_fetch, review, review_pr

logger = logging.getLogger(__name__)

GH_TIMEOUT = 15
CACHE_SECONDS = 60
# The PRs tab's list is kept longer: it says how old it is and has a refresh button.
INBOX_CACHE_SECONDS = 3600
MAX_AGE_SECONDS = 24 * 3600
FIELDS = "number,title,author,createdAt,updatedAt,isDraft,headRefName,baseRefName,body,url"
# By repo, not folder: what gh said (_fetch), shared by all worktrees of the repo.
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


def _gh_json(workdir: str, args: list[str], timeout: int | None = None):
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
            timeout=timeout or GH_TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return GhError(f"gh did not answer within {timeout or GH_TIMEOUT}s (offline?)")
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


_GITHUB_URL = re.compile(r"github\.com[:/]+([^/\s]+)/([^/\s]+?)(?:\.git)?/?$")


def _your_fork(workdir: str) -> tuple[str, str, str] | None:
    """(remote, owner, name) of the checkout's GitHub remote that the signed-in account
    owns, when there is one. A fork checkout often has ``origin`` pointing at upstream
    and the user's fork under another name; gh's own default would then list upstream's
    pull requests. None (keep gh's default) when no remote is the user's."""
    try:
        out = _git(workdir, "remote", "-v", timeout=10)
    except review.ReviewError:
        return None
    remotes: list[tuple[str, str, str]] = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 3 or parts[2] != "(fetch)":
            continue
        m = _GITHUB_URL.search(parts[1])
        if m:
            remotes.append((parts[0], m.group(1), m.group(2)))
    if not remotes:
        return None
    me = (_login(workdir) or "").lower()
    return next((r for r in remotes if me and r[1].lower() == me), None)


def _repo_args(workdir: str) -> list[str]:
    """``-R owner/name`` for gh when the checkout has the user's fork, else nothing."""
    fork = _your_fork(workdir)
    return ["-R", f"{fork[1]}/{fork[2]}"] if fork else []


GRAPHQL_TIMEOUT = 20


def _empty(reason: str) -> dict:
    return {"available": False, "groups": [], "needs": 0, "drafts_hidden": 0, "reason": reason}


def _keeps(found: dict) -> bool:
    """A list worth keeping for an hour: gh gave one, and said who you are. Without that
    nothing is yours or asked of you, and it is asked again after a minute."""
    return bool(found["available"] and found.get("login"))


def _repo_key(workdir: str) -> str | None:
    """The repo behind a folder: the same for all its worktrees, however they are reached."""
    key = auto_fetch.repo_key(Path(workdir))
    return str(Path(key).resolve()) if key else None


def _watch_branch(workdir: str) -> str:
    """The branch the repo's primary checkout is on: where this machine's pushes land
    (the fork ships on my-local-changes while GitHub's default branch stayed main).
    Empty when there is none (detached, bare): the query then resolves no ref. A
    feature-branch checkout is fine: its history joins the default branch's (_commits),
    and commits of its open PR never make rows (pr_triage)."""
    key = _repo_key(workdir)
    if not key:
        return ""
    try:
        return _git(key, "branch", "--show-current", timeout=10)
    except review.ReviewError:
        return ""


def _commits(repo: dict) -> list[dict]:
    """The watched branch's and the default branch's recent commits as one list, newest
    first, each once. The watched branch carries this machine's pushes; the default
    branch adds what landed there after a feature checkout branched off."""
    seen: set[str] = set()
    out: list[dict] = []
    for ref in (repo.get("pushes"), repo.get("defaultBranchRef")):
        history = (((ref or {}).get("target") or {}).get("history")) or {}
        for c in history.get("nodes") or []:
            if isinstance(c, dict) and str(c.get("oid") or "") not in seen:
                seen.add(str(c.get("oid") or ""))
                out.append(c)
    out.sort(key=lambda c: str(c.get("committedDate") or ""), reverse=True)
    return out


def _fetch(workdir: str) -> dict:
    """What GitHub says of the repo's PRs: the same from every worktree of it."""
    from lumbergh import pr_triage

    fork = _your_fork(workdir)
    now = pr_triage.now_utc()
    since = (now - timedelta(hours=pr_triage.MERGED_HOURS)).isoformat()
    raw = _gh_json(
        workdir,
        [
            "api",
            "graphql",
            "-F",
            f"owner={fork[1]}" if fork else "owner={owner}",
            "-F",
            f"name={fork[2]}" if fork else "name={repo}",
            # -f, not -F: these are literal strings, no {placeholder} or @file handling.
            "-f",
            f"since={since}",
            "-f",
            f"branch=refs/heads/{_watch_branch(workdir)}",
            "-f",
            "query=" + pr_triage.QUERY,
        ],
        timeout=GRAPHQL_TIMEOUT,
    )
    repo = ((raw.get("data") or {}).get("repository") or None) if isinstance(raw, dict) else None
    if not isinstance(repo, dict):
        return _empty(
            raw.reason if isinstance(raw, GhError) else "gh gave no list of pull requests"
        )
    return {
        "available": True,
        "open": [p for p in (repo.get("open") or {}).get("nodes") or [] if isinstance(p, dict)],
        "merged": [p for p in (repo.get("merged") or {}).get("nodes") or [] if isinstance(p, dict)],
        "commits": _commits(repo),
        "ships": [s for s in (repo.get("ships") or {}).get("nodes") or [] if isinstance(s, dict)],
        "login": _login(workdir) or "",
        "teams": _my_teams(workdir),
        "at": now,
    }


def _sorted_for(workdir: str, found: dict) -> dict:
    """The repo's list as this worktree shows it: its own branch's PR is marked."""
    if not found["available"]:
        return found
    from lumbergh import pr_triage

    try:
        branch = _git(workdir, "branch", "--show-current", timeout=10) or None
    except review.ReviewError:
        branch = None
    box = pr_triage.triage(
        found["open"],
        found["merged"],
        found["login"],
        found["teams"],
        found["at"],
        branch,
        commits=found.get("commits") or [],
        ships=found.get("ships") or [],
    )
    shown = found["open"] or any(g["rows"] for g in box["groups"])
    return {
        "available": True,
        **box,
        "reason": None if shown else "No open pull requests.",
        "fetched_at": found["at"].isoformat(),
        "login": found["login"],
    }


def inbox(workdir: str, refresh: bool = False, any_age: bool = False) -> dict:
    """The PRs tab: the repo's open PRs (and ones merged in the last hours) sorted by what
    each needs from you (lumbergh.pr_triage). One ``gh api graphql`` call per refresh,
    plus the login and teams, asked once; the answer serves every worktree of the repo.
    ``refresh`` skips the cache; ``any_age`` takes a list from it however old, for a page
    that shows its age and asks again by itself."""
    key = _repo_key(workdir)
    if not key:
        return _empty("This folder is not a git repository.")
    hit = _cache.get(key)
    if hit and not refresh:
        good = _keeps(hit[1])
        keep = INBOX_CACHE_SECONDS if good else CACHE_SECONDS
        if (any_age and good) or time.monotonic() - hit[0] < keep:
            return _sorted_for(workdir, hit[1])
    found = _fetch(workdir)
    # gh failing once does not cost the list there was.
    if _keeps(found) or not (hit and _keeps(hit[1])):
        _cache[key] = (time.monotonic(), found)
    return _sorted_for(workdir, found)


def _pr(workdir: str, number: int) -> dict:
    data = _gh_json(
        workdir,
        [
            "pr",
            "view",
            str(number),
            *_repo_args(workdir),
            "--json",
            FIELDS + ",state,statusCheckRollup,headRefOid",
        ],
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
    from lumbergh import review_queue

    now = time.time()
    for d in root.iterdir():
        if review_queue.holds(str(d)):
            continue  # a queued PR's copy goes when its row is finished
        job = review.get(review.folder_key(str(d)))
        # A copy the session may still be reading (review sent, no answer yet) stays.
        mine = job is not None and job.owner == owner and job.state not in ("running", "sent")
        try:
            age = now - d.stat().st_mtime
        except FileNotFoundError:
            continue  # the queue took it away just now
        stale = age > MAX_AGE_SECONDS and (job is None or job.state != "running")
        if mine or stale:
            remove_checkout(str(d))


def _fetch_head(workdir: str, remote: str, number: int) -> str:
    """Fetch PR ``number`` and return its commit. Through a ref of our own, removed again
    at once: FETCH_HEAD is shared, so two PRs of one repo fetched together could each read
    the other's."""
    ref = f"refs/lumbergh/pr-{number}-{uuid.uuid4().hex[:8]}"
    _git(
        workdir,
        "fetch",
        "--quiet",
        "--no-tags",
        remote,
        f"+pull/{number}/head:{ref}",
        timeout=120,
    )
    try:
        return _git(workdir, "rev-parse", ref)
    finally:
        _git(workdir, "update-ref", "-d", ref)


def prepare(workdir: str, number: int, owner: str, tag: str = "") -> tuple[str, dict, str]:
    """Fetch PR ``number`` and make its throwaway checkout: (folder, pr, base_sha).
    ``tag`` ends the folder's name (the queue's own: a copy per queued row)."""
    pr = _pr(workdir, number)
    fork = _your_fork(workdir)
    remote = fork[0] if fork else "origin"
    head = _fetch_head(workdir, remote, number)
    base_name = str(pr.get("baseRefName") or "")
    base_sha = None
    for ref in (f"{remote}/{base_name}", base_name):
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
    folder = root / f"{repo}-pr{number}-{head[:8]}{tag}"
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


def start_review(
    workdir: str,
    number: int,
    owner: str,
    *,
    note: str | None = None,
    reviewer: str | None = None,
    run_checks: bool = False,
    tag: str = "",
    queued: bool = False,
) -> tuple[str, review.Job]:
    """The fresh first pass over PR ``number``, as the queue starts it: (job key, job)."""
    folder, pr, base = prepare(workdir, number, owner=owner, tag=tag)
    head = _git(folder, "rev-parse", "HEAD")
    said = discussion(workdir, number, folder, head)
    key = review.folder_key(folder)
    job = review.start(
        key,
        folder,
        goal(pr, said),
        note,
        reviewer or review.DEFAULT_REVIEWER,
        review.Scope(kind="since", commit=base, uncommitted=False),
        run_checks=run_checks,
        folder=folder,
        owner=owner,
        pr=number,
        ci=ci_summary(pr, head),
        pr_body=str(pr.get("body") or ""),
        pr_discussion=said,
        pr_url=str(pr.get("url") or "") or None,
        queued=queued,
    )
    return key, job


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


def moved(reviewed: str | None, now: str | None) -> dict | None:
    """A PR with new commits since its review: the reviewed and the current head, shortened."""
    if not reviewed or not now or reviewed == now:
        return None
    return {"reviewed": reviewed[:7], "now": now[:7]}


def _last_review(jobs: list[review.Job]) -> review.Job:
    """The review a row speaks of: the latest, but a first pass alone never hides a full
    review of the same commit."""
    last = max(jobs, key=lambda j: j.finished_at or "")
    full = [j for j in jobs if review.full(j) and j.head == last.head]
    return max(full, key=lambda j: j.finished_at or "") if full else last


def with_reviews(box: dict) -> dict:
    """The PRs tab's list with each PR's last saved review: when, its verdict, and whether the
    PR has new commits since. Asks GitHub nothing."""
    jobs = review.of_prs()

    def row(p: dict) -> dict:
        mine = jobs.get(p.get("url") or "")
        if not mine:
            return p
        job = _last_review(mine)
        # The list may be older than the review, and then it knows less than the review did.
        newer = (box.get("fetched_at") or "") > job.started_at
        return {
            **p,
            "reviewed": {
                "at": job.finished_at,
                **review.outcome(job),
                "moved": moved(job.head, p.get("commit")) if newer else None,
            },
        }

    return {
        **box,
        "groups": [{**g, "rows": [row(p) for p in g["rows"]]} for g in box.get("groups") or []],
    }


def saved_review(workdir: str, number: int) -> dict | None:
    """The review a row's label speaks of, to read: both passes' text. From the list as last
    fetched, however old: the row was on the page, and reading asks GitHub nothing."""
    hit = _cache.get(_repo_key(workdir) or "")
    box = _sorted_for(workdir, hit[1]) if hit else inbox(workdir)
    rows = [p for g in box.get("groups") or [] for p in g["rows"]]
    url = next((p.get("url") for p in rows if p.get("number") == number), None)
    jobs = review.of_prs().get(url or "")
    if not jobs:
        return None
    job = _last_review(jobs)
    return {
        "number": number,
        "at": job.finished_at,
        **review.outcome(job),
        "answer": review._read(job.response_path),
        "review": review._read(job.path),
        "path": job.path,
    }


_heads: dict[tuple[str, int], tuple[float, str | None]] = {}


def head_now(workdir: str, number: int) -> str | None:
    """The PR's current head commit on GitHub (cached a minute), or None."""
    key = (workdir, number)
    hit = _heads.get(key)
    if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
        return hit[1]
    data = _gh_json(
        workdir, ["pr", "view", str(number), *_repo_args(workdir), "--json", "headRefOid"]
    )
    head = (str(data.get("headRefOid") or "") or None) if isinstance(data, dict) else None
    _heads[key] = (time.monotonic(), head)
    return head


# What people already said on the PR: its comments, reviews and inline review threads.
_DISCUSSION_QUERY = (
    "query($owner: String!, $name: String!, $number: Int!) {"
    " repository(owner: $owner, name: $name) { pullRequest(number: $number) {"
    " author { login }"
    " comments(last: 40) { totalCount nodes { author { login __typename } createdAt body } }"
    " reviews(last: 40) { totalCount nodes { author { login __typename } state submittedAt body } }"
    " reviewThreads(first: 50) { totalCount nodes { isResolved isOutdated path line"
    " comments(first: 20) { totalCount nodes { author { login __typename } createdAt body } } } }"
    " } } }"
)
COMMENT_MAX_CHARS = 2_000
_REVIEW_WORDS = {
    "APPROVED": "approved",
    "CHANGES_REQUESTED": "requested changes",
    "COMMENTED": "commented",
    "DISMISSED": "review dismissed",
}


def _when(stamp: str, head_at: str | None) -> str:
    """``2026-12-09``, plus whether that was before or after the reviewed commit."""
    day = stamp[:10] or "?"
    if not stamp or not head_at:
        return day
    try:
        before = datetime.fromisoformat(stamp) < datetime.fromisoformat(head_at)
    except ValueError:
        return day
    return f"{day}, {'before' if before else 'after'} the reviewed commit"


def _author(item: dict) -> str | None:
    return str((item.get("author") or {}).get("login") or "") or None


def _who(item: dict, pr_author: str | None) -> str:
    """The commenter's login, marked when GitHub says it is a bot or the PR's author."""
    login = _author(item)
    marks = []
    if (item.get("author") or {}).get("__typename") == "Bot":
        marks.append("bot")
    if login and login == pr_author:
        marks.append("PR author")
    return (login or "someone") + (f" [{', '.join(marks)}]" if marks else "")


def _said(
    item: dict, head_at: str | None, pr_author: str | None, stamp_key: str = "createdAt"
) -> tuple[str, str]:
    who = _who(item, pr_author)
    body = str(item.get("body") or "").strip()
    if len(body) > COMMENT_MAX_CHARS:
        body = body[:COMMENT_MAX_CHARS] + " [comment cut here]"
    return f"{who} ({_when(str(item.get(stamp_key) or ''), head_at)})", body


def _quote(body: str, indent: str) -> str:
    return "\n".join(indent + line for line in body.splitlines())


def _nodes(conn) -> list[dict]:
    return [n for n in (conn or {}).get("nodes") or [] if isinstance(n, dict)]


def _general(pr: dict, head_at: str | None) -> list[str]:
    """The PR's comments and reviews, oldest first."""
    said: list[tuple[str, str]] = []
    for c in _nodes(pr.get("comments")):
        head, body = _said(c, head_at, _author(pr))
        if body:
            said.append((str(c.get("createdAt") or ""), f"- {head}:\n{_quote(body, '  ')}"))
    for r in _nodes(pr.get("reviews")):
        state = str(r.get("state") or "").upper()
        head, body = _said(r, head_at, _author(pr), "submittedAt")
        if not body and state not in ("APPROVED", "CHANGES_REQUESTED"):
            continue  # an empty "commented" review is just the wrapper of inline comments
        word = _REVIEW_WORDS.get(state, state.lower() or "reviewed")
        line = f"- {head}, review: {word}" + (f":\n{_quote(body, '  ')}" if body else "")
        said.append((str(r.get("submittedAt") or ""), line))
    return [line for _, line in sorted(said, key=lambda t: t[0])]


def _threads(nodes: list[dict], resolved: bool, pr: dict, head_at: str | None) -> list[str]:
    """The PR's inline review threads that are resolved, or that are not."""
    threads = []
    for t in nodes:
        if bool(t.get("isResolved")) is not resolved:
            continue
        said = [_said(c, head_at, _author(pr)) for c in _nodes(t.get("comments"))]
        said = [(h, b) for h, b in said if b]
        if not said:
            continue
        where = str(t.get("path") or "?") + (f":{t['line']}" if t.get("line") else "")
        marks = ["resolved" if t.get("isResolved") else "unresolved"]
        if t.get("isOutdated"):
            marks.append("outdated: the code it was on has changed")
        threads.append(
            f"- Thread on {where} ({', '.join(marks)}):\n"
            + "\n".join(f"  - {h}:\n{_quote(b, '    ')}" for h, b in said)
        )
    return threads


def render_discussion(pr: dict, head_at: str | None) -> str | None:
    """A PR's comments, reviews and review threads (GraphQL's shape) as text for the
    reviewer, or None when nobody has said anything."""
    nodes = _nodes(pr.get("reviewThreads"))
    # Open threads first: a long discussion is cut at the end, and these are what is asked.
    parts = []
    for title, lines in (
        ("Open inline review threads", _threads(nodes, False, pr, head_at)),
        ("Comments and reviews", _general(pr, head_at)),
        ("Resolved inline review threads", _threads(nodes, True, pr, head_at)),
    ):
        if lines:
            parts.append(f"{title}:\n" + "\n".join(lines))
    if parts and _more_there(pr, nodes):
        parts.insert(0, review_pr.DISCUSSION_PARTLY)
    return "\n\n".join(parts) or None


def _more_there(pr: dict, threads: list[dict]) -> bool:
    """GitHub holds more than the query asked for."""
    asked = [pr.get("comments"), pr.get("reviews"), pr.get("reviewThreads")]
    asked += [t.get("comments") for t in threads]
    return any(int((c or {}).get("totalCount") or 0) > len(_nodes(c)) for c in asked)


def discussion(workdir: str, number: int, folder: str, head: str) -> str | None:
    """What people already said on PR ``number``, rendered, or None. Best effort: a
    failure (gh, offline, an odd answer) is said as such, and never fails the review."""
    try:
        fork = _your_fork(workdir)
        raw = _gh_json(
            workdir,
            [
                "api",
                "graphql",
                "-F",
                f"owner={fork[1]}" if fork else "owner={owner}",
                "-F",
                f"name={fork[2]}" if fork else "name={repo}",
                "-F",
                f"number={int(number)}",
                "-f",
                "query=" + _DISCUSSION_QUERY,
            ],
            timeout=GRAPHQL_TIMEOUT,
        )
        repo = (raw.get("data") or {}).get("repository") if isinstance(raw, dict) else None
        pr = (repo or {}).get("pullRequest") if isinstance(repo, dict) else None
        if not isinstance(pr, dict):
            why = raw.reason if isinstance(raw, GhError) else "an odd answer"
            logger.warning("could not read the discussion of PR #%s: %s", number, why)
            return review_pr.DISCUSSION_UNREAD
        try:
            head_at = _git(folder, "show", "-s", "--format=%cI", head, timeout=10) or None
        except review.ReviewError:
            head_at = None
        return render_discussion(pr, head_at)
    except Exception:
        logger.warning("could not read the discussion of PR #%s", number, exc_info=True)
        return review_pr.DISCUSSION_UNREAD


def goal(pr: dict, discussion: str | None = None) -> str | None:
    return review_pr.goal(
        {
            "number": pr.get("number"),
            "title": str(pr.get("title") or ""),
            "body": str(pr.get("body") or ""),
        },
        discussion,
    )


def reset() -> None:
    """Forget cached inboxes (tests)."""
    _cache.clear()
    _me.clear()
    _teams.clear()
    _heads.clear()
