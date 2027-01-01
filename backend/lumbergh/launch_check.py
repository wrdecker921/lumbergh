"""May Claude be started with ``--continue`` in a folder now? For the scripts that type it
into tmux themselves (local/lb-spin, bootstrap.sh); the server asks itself, in
routers/sessions._check_launch.

While a review loop runs, its reviewer's conversation is the newest in the folder
(review_memory), and ``--continue`` would pick that up. A server that runs is asked with the
same check, which also makes the next review wait until this start has its conversation. With
no answer from one, the records on disk say whether such a conversation was left there: by a
review of a server that is down, which its next start clears up.

CLI: ``lb launch-check FOLDER``; exit 0: go ahead; 1: not now, and why.
"""

from __future__ import annotations

from pathlib import Path

import httpx

from lumbergh import review, review_change, review_memory

WHY = (
    "a review loop's reviewer has its conversation in this folder, and claude --continue "
    "could pick that up"
)


def _server_says(folder: str) -> tuple[bool, str] | None:
    """(may it, why not); None when no server gave an answer."""
    from lumbergh.agent_cli.main import _request

    try:
        resp = _request("POST", "/api/review/launch-check", json={"path": folder}, timeout=10)
        if resp.status_code == 409:
            return False, str(resp.json().get("detail") or WHY)
        return (True, "") if resp.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        return None


def left_there(folder: str) -> bool:
    """A reviewer's conversation is where ``claude --continue`` in ``folder`` finds it."""
    root = review.review_root(folder)
    return any(
        change.reviewer["cwd"] == root and review_memory._in_claude(change.reviewer["id"])
        for change in review_change.every()
        if change.reviewer
    )


def may_continue(folder: str) -> tuple[bool, str]:
    said = _server_says(folder)
    if said is None:
        return (False, WHY) if left_there(folder) else (True, "")
    return said


def run(folder: str) -> int:
    ok, why = may_continue(str(Path(folder).expanduser().resolve()))
    if not ok:
        print(why)
    return 0 if ok else 1
