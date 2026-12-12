"""Sort a repo's pull requests by what each one needs from you (the PRs tab).

Pure functions over GitHub's GraphQL shape (``QUERY`` below, one ``gh api graphql`` call
per refresh): no gh, no clock of their own, so every rule is testable on made-up data.

Groups, top to bottom; a PR appears once, in the first group it qualifies for, and may
carry more than one tag:

1. needs   - your to-do box: open 7+ days ("7d+", pinned first), the ball is back with
             you after your review ("back to you"), you were @mentioned and have not
             answered ("mentioned"), or a review is asked of you or a team you are in
             ("requested"). Drafts only when requested or mentioned.
2. author  - you reviewed and nothing has happened since: the author (after your comments or
             change requests) or other reviewers (after your approval) are next.
3. approved - approved by GitHub's review rules, not merged yet.
4. merged  - everything merged in the last MERGED_HOURS; the ones you were involved in
             (authored, reviewed, requested, mentioned) are tagged "you" and listed first.
5. other   - everything else open that is not a draft (drafts are counted, not listed).
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

STALE_DAYS = 7
MERGED_HOURS = 12
OPEN_LIMIT = 50
MERGED_LIMIT = 30

_PR_FIELDS = """
  number title url isDraft createdAt updatedAt mergedAt additions deletions
  reviewDecision headRefName body
  author { login }
  reviewRequests(first: 20) { nodes { requestedReviewer {
    __typename ... on User { login } ... on Team { slug name } } } }
  reviews(last: 40) { nodes { author { login } state submittedAt body } }
  comments(last: 40) { nodes { author { login } createdAt body } }
  reviewThreads(first: 50) { nodes { isResolved
    comments(first: 20) { nodes { author { login } createdAt body } } } }
  commits(last: 20) { nodes { commit { committedDate
    statusCheckRollup { state } } } }
  timelineItems(last: 20, itemTypes: [REVIEW_REQUESTED_EVENT]) { nodes {
    ... on ReviewRequestedEvent { createdAt requestedReviewer {
      __typename ... on User { login } ... on Team { slug name } } } } }
"""

# One call: open PRs, and the most recently updated merged ones (a PR merged in the last
# MERGED_HOURS was updated at least that recently, so it is in this window).
QUERY = (
    "query($owner: String!, $name: String!) { repository(owner: $owner, name: $name) {"
    f" open: pullRequests(states: OPEN, first: {OPEN_LIMIT},"
    " orderBy: {field: UPDATED_AT, direction: DESC}) { nodes {" + _PR_FIELDS + "} }"
    f" merged: pullRequests(states: MERGED, first: {MERGED_LIMIT},"
    " orderBy: {field: UPDATED_AT, direction: DESC}) { nodes {" + _PR_FIELDS + "} }"
    " } }"
)

GROUPS = [
    ("needs", "Needs you"),
    ("author", "Waiting on others"),
    ("approved", "Approved, not merged"),
    ("merged", f"Merged (last {MERGED_HOURS} hours)"),
    ("other", "Other open"),
]
# Inside "Needs you": what pinned it there, most urgent first.
_NEEDS_ORDER = ["7d+", "back to you", "mentioned", "requested"]

_CI = {
    "SUCCESS": "passing",
    "FAILURE": "failing",
    "ERROR": "failing",
    "PENDING": "running",
    "EXPECTED": "running",
}


def _t(iso: str | None) -> datetime | None:
    if not iso:
        return None
    try:
        return datetime.fromisoformat(iso)
    except ValueError:
        return None


def _nodes(obj: dict | None, key: str) -> list[dict]:
    block = (obj or {}).get(key) or {}
    return [n for n in block.get("nodes") or [] if isinstance(n, dict)]


def _login(node: dict | None) -> str:
    return str(((node or {}).get("author") or {}).get("login") or "")


def _reviewer_is_me(reviewer: dict | None, me: str, teams: set[str]) -> bool:
    r = reviewer or {}
    if r.get("__typename") == "User":
        return r.get("login") == me
    if r.get("__typename") == "Team":
        return bool({str(r.get(k) or "").lower() for k in ("slug", "name")} & teams)
    return False


def _mention_pattern(me: str, teams: set[str]) -> re.Pattern:
    # @login, or @org/team for a team you are in; not part of a longer name or address.
    names = [re.escape(me)] + [re.escape(t) for t in teams if "/" in t]
    return re.compile(r"(?<![\w@])@(" + "|".join(names) + r")(?![\w/-])", re.IGNORECASE)


def _texts(pr: dict) -> list[tuple[str, datetime | None, str]]:
    """Every (author, when, text) on the PR: body, comments, reviews, review comments."""
    out = [(_login(pr), _t(pr.get("createdAt")), str(pr.get("body") or ""))]
    out += [
        (_login(c), _t(c.get("createdAt")), str(c.get("body") or ""))
        for c in _nodes(pr, "comments")
    ]
    out += [
        (_login(r), _t(r.get("submittedAt")), str(r.get("body") or ""))
        for r in _nodes(pr, "reviews")
    ]
    for th in _nodes(pr, "reviewThreads"):
        out += [
            (_login(c), _t(c.get("createdAt")), str(c.get("body") or ""))
            for c in _nodes(th, "comments")
        ]
    return out


def _my_last_word(pr: dict, me: str) -> datetime | None:
    """When you last reviewed or commented anywhere on the PR."""
    times = [when for who, when, _ in _texts(pr) if who == me and when]
    return max(times) if times else None


def _requested(pr: dict, me: str, teams: set[str]) -> tuple[bool, datetime | None]:
    """Asked of you or your team now; when (the latest such request event)."""
    asked = any(
        _reviewer_is_me(n.get("requestedReviewer"), me, teams) for n in _nodes(pr, "reviewRequests")
    )
    when = [
        t
        for e in _nodes(pr, "timelineItems")
        if _reviewer_is_me(e.get("requestedReviewer"), me, teams)
        and (t := _t(e.get("createdAt"))) is not None
    ]
    return asked, (max(when) if when else None)


def _mentioned(pr: dict, me: str, teams: set[str]) -> datetime | None:
    """The latest unanswered @mention of you: after your own last word on the PR."""
    if not me:
        return None
    pattern = _mention_pattern(me, teams)
    hits = [when for who, when, text in _texts(pr) if who != me and when and pattern.search(text)]
    if not hits:
        return None
    latest = max(hits)
    last = _my_last_word(pr, me)
    return latest if last is None or latest > last else None


def _my_review(pr: dict, me: str) -> dict | None:
    mine = [
        r
        for r in _nodes(pr, "reviews")
        if _login(r) == me and r.get("state") in ("COMMENTED", "CHANGES_REQUESTED", "APPROVED")
    ]
    mine.sort(key=lambda r: r.get("submittedAt") or "")
    return mine[-1] if mine else None


def _back_to_me(pr: dict, me: str, since: datetime, requested_at: datetime | None) -> list[str]:
    """What happened after your review that puts the ball back with you (empty: nothing)."""
    said = []
    new_commits = sum(
        1
        for n in _nodes(pr, "commits")
        if (t := _t((n.get("commit") or {}).get("committedDate"))) and t > since
    )
    if new_commits:
        said.append(f"{new_commits} new commit{'s' if new_commits > 1 else ''}")
    mine = [
        th
        for th in _nodes(pr, "reviewThreads")
        if any(_login(c) == me for c in _nodes(th, "comments"))
    ]
    if mine:
        resolved = sum(1 for th in mine if th.get("isResolved"))
        replies = 0
        for th in mine:
            comments = _nodes(th, "comments")
            mine_times = [
                t for c in comments if _login(c) == me and (t := _t(c.get("createdAt"))) is not None
            ]
            mine_last = max(mine_times) if mine_times else None
            if any(
                _login(c) != me and (t := _t(c.get("createdAt"))) and mine_last and t > mine_last
                for c in comments
            ):
                replies += 1
        if resolved:
            said.append(f"{resolved}/{len(mine)} threads resolved")
        if replies:
            said.append(f"{replies} repl{'ies' if replies > 1 else 'y'}")
    if requested_at and requested_at > since:
        said.append("re-requested")
    return said


def _ci(pr: dict) -> str:
    commits = _nodes(pr, "commits")
    if not commits:
        return ""
    roll = (commits[-1].get("commit") or {}).get("statusCheckRollup") or {}
    return _CI.get(str(roll.get("state") or ""), "")


def _row(pr: dict, branch: str | None, me: str) -> dict:
    author = _login(pr)
    return {
        "number": pr.get("number"),
        "title": str(pr.get("title") or ""),
        "url": str(pr.get("url") or ""),
        "author": author,
        "createdAt": pr.get("createdAt"),
        "updatedAt": pr.get("updatedAt"),
        "mergedAt": pr.get("mergedAt"),
        "draft": bool(pr.get("isDraft")),
        "head": str(pr.get("headRefName") or ""),
        "additions": int(pr.get("additions") or 0),
        "deletions": int(pr.get("deletions") or 0),
        "approved": pr.get("reviewDecision") == "APPROVED",
        # The PR of the branch this session is on: its own work, reviewed from Git.
        "own": bool(branch) and pr.get("headRefName") == branch,
        # Your own PR: its tests and linters run by default when reviewed.
        "mine": bool(me) and author == me,
        "ci": _ci(pr),
        "tags": [],
        "detail": "",
    }


def _involved(pr: dict, me: str, teams: set[str]) -> bool:
    if not me:
        return False
    if _login(pr) == me or _my_review(pr, me) or _my_last_word(pr, me):
        return True
    if _requested(pr, me, teams)[1] is not None:
        return True
    pattern = _mention_pattern(me, teams)
    return any(pattern.search(text) for _, _, text in _texts(pr))


def _place(pr: dict, me: str, teams: set[str], now: datetime, branch: str | None):
    """(group, sort key, row) for one open PR, or None for a draft that stays hidden."""
    row = _row(pr, branch, me)
    created = _t(pr.get("createdAt")) or now
    asked, asked_at = _requested(pr, me, teams)
    mention_at = _mentioned(pr, me, teams)
    review = _my_review(pr, me)
    open_review = review is not None and review.get("state") in ("COMMENTED", "CHANGES_REQUESTED")
    reviewed_at = (_t(review.get("submittedAt")) if review else None) or created
    back = (
        _back_to_me(pr, me, reviewed_at, asked_at if asked else None)
        if review is not None and open_review
        else []
    )
    tags, waits = [], []
    if not row["draft"] and created <= now - timedelta(days=STALE_DAYS):
        tags.append("7d+")
        waits.append(created)
    if back:
        tags.append("back to you")
        waits.append(reviewed_at)
    if mention_at:
        tags.append("mentioned")
        waits.append(mention_at)
    if asked and not row["approved"] and not back:
        tags.append("requested")
        waits.append(asked_at or created)
    if row["draft"] and not ({"mentioned", "requested", "back to you"} & set(tags)):
        return None
    if tags:
        row["tags"], row["detail"] = tags, ", ".join(back)
        return "needs", (min(_NEEDS_ORDER.index(x) for x in tags), min(waits)), row
    if review and not row["approved"]:
        said = {"COMMENTED": "commented", "CHANGES_REQUESTED": "asked for changes"}
        row["tags"] = [f"you {said.get(review['state'], 'approved')}"]
        return "author", (created,), row
    if row["approved"]:
        row["tags"] = ["approved"]
        return "approved", (created,), row
    return "other", (created,), row


def triage(
    open_prs: list[dict],
    merged_prs: list[dict],
    me: str,
    teams: set[str],
    now: datetime,
    branch: str | None = None,
) -> dict:
    """{groups: [{key, title, rows}], needs: count, drafts_hidden}."""
    groups: dict[str, list[tuple[tuple, dict]]] = {k: [] for k, _ in GROUPS}
    drafts_hidden = 0
    for pr in open_prs:
        placed = _place(pr, me, teams, now, branch)
        if placed is None:
            drafts_hidden += 1
            continue
        key, order, row = placed
        groups[key].append((order, row))
    merged_after = now - timedelta(hours=MERGED_HOURS)
    for pr in merged_prs:
        merged_at = _t(pr.get("mergedAt"))
        if not merged_at or merged_at < merged_after:
            continue
        row = _row(pr, branch, me)
        mine = _involved(pr, me, teams)
        row["tags"] = ["merged", "you"] if mine else ["merged"]
        groups["merged"].append(((0 if mine else 1, -merged_at.timestamp()), row))
    out = [
        {
            "key": key,
            "title": title,
            "rows": [r for _, r in sorted(groups[key], key=lambda x: x[0])],
        }
        for key, title in GROUPS
    ]
    return {"groups": out, "needs": len(groups["needs"]), "drafts_hidden": drafts_hidden}


def now_utc() -> datetime:
    return datetime.now(tz=UTC)
