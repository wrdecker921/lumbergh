"""Review changes: start a second-opinion review of a session and hand it back (see
lumbergh.review). Every endpoint is a sync def: they run git and tmux."""

import subprocess
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from lumbergh import agent_restart, review, review_checks
from lumbergh.idle_detector import SessionState
from lumbergh.idle_monitor import idle_monitor, tmux_ref
from lumbergh.routers.sessions import get_session_workdir
from lumbergh.tmux_pty import send_text

router = APIRouter(prefix="/api", tags=["review"])


@router.get("/sessions/{name}/review")
def review_status(name: str):
    try:
        commits = review.recent_commits(str(get_session_workdir(name)))
    except (HTTPException, review.ReviewError):
        commits = []
    try:
        checks = [c.label for c in review_checks.detect(str(get_session_workdir(name)))]
    except HTTPException:
        checks = []
    return {
        "checks": checks,
        "recentCommits": commits,
        "job": review.as_dict(review.get(name)),
        "busy": review.busy(),
        "reviewers": {k: v["label"] for k, v in review.reviewers().items()},
        "default": review.DEFAULT_REVIEWER,
        "lastReviewed": review.last_reviewed(name),
    }


class StartBody(BaseModel):
    note: str | None = Field(default=None, max_length=2000)
    reviewer: str | None = None
    # auto (since last review / the branch / the last 10), last_n, or since a commit.
    scope: str = "auto"
    n: int | None = None
    commit: str | None = Field(default=None, max_length=64)
    # Run the project's tests and linters first and give the reviewer the results.
    run_checks: bool = True
    # False: review committed changes only.
    uncommitted: bool = True
    # Only these repo-relative paths, e.g. ["frontend/"]: for a change too big to review
    # whole. Plain paths only (no pathspec magic, no "..", nothing absolute).
    paths: list[str] = Field(default_factory=list, max_length=10)


@router.post("/sessions/{name}/review")
def start_review(name: str, body: StartBody | None = None):
    body = body or StartBody()
    workdir = get_session_workdir(name)
    # The goal comes from the commit messages, never the session's latest reply, which is
    # often about something unrelated (kricanovo's review got a household to-do list).
    goal = None
    try:
        job = review.start(
            name,
            str(workdir),
            goal,
            body.note,
            body.reviewer or review.DEFAULT_REVIEWER,
            _scope(body),
            run_checks=body.run_checks,
        )
    except review.ReviewError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    return {"job": review.as_dict(job)}


def _hand_back(key: str, session: str):
    """Type the hand-back line for review ``key`` into ``session`` (one with Claude
    running, idle). The line points at the saved review; nothing else is typed."""
    job = review.get(key)
    if not job or job.state != "ready" or not job.path:
        raise HTTPException(status_code=409, detail="no finished review to send")
    if session not in idle_monitor.live_targets():
        raise HTTPException(status_code=404, detail=f"no live session named {session}")
    blocker = agent_restart.restart_blocker(tmux_ref(session))
    if blocker == "no agent is running in this session":
        raise HTTPException(
            status_code=409, detail=f"{session} has no Claude running to answer the review"
        )
    if idle_monitor.get_state(session) is not SessionState.IDLE:
        raise HTTPException(status_code=409, detail="the session is busy; send it when idle")
    if not send_text(tmux_ref(session), review.handback_prompt(job.path)):
        raise HTTPException(status_code=500, detail=f"could not type into {session}")
    idle_monitor.note_input(session)
    if key != session:
        job.sent_to = session
    review.mark(key, "sent")
    return {"job": review.as_dict(job)}


@router.post("/sessions/{name}/review/send")
def send_review(name: str):
    """Hand the finished review to the session: one line pointing at the saved file."""
    return _hand_back(name, name)


@router.post("/sessions/{name}/review/dismiss")
def dismiss_review(name: str):
    job = review.get(name)
    if job and job.state != "running":
        review.mark(name, "dismissed")
    return {"job": review.as_dict(review.get(name))}


# Reviewing a folder that is not a session's own, e.g. the dev worktree. Same review,
# same protections; the answer goes to a session the user picks, never a guessed one.


def _folder(path: str) -> str:
    """A real directory inside a git work tree under the user's home, or 400."""
    p = Path(path).expanduser().resolve()
    home = Path.home().resolve()
    ok = p.is_dir() and p.is_relative_to(home)
    if ok:
        r = subprocess.run(
            ["git", "-C", str(p), "rev-parse", "--is-inside-work-tree"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        ok = r.stdout.strip() == "true"
    if not ok:
        raise HTTPException(status_code=400, detail=f"{path} is not a git folder in your home")
    return str(p)


@router.get("/review/folder")
def folder_status(path: str):
    folder = _folder(path)
    key = review.folder_key(folder)
    return {
        "job": review.as_dict(review.get(key)),
        "busy": review.busy(),
        "checks": [c.label for c in review_checks.detect(folder)],
        "recentCommits": review.recent_commits(folder),
        "lastReviewed": review.last_reviewed(key),
    }


def _scope(body: StartBody) -> review.Scope:
    paths = [p.strip() for p in body.paths if p.strip()]  # blanks (" ", ",a") are dropped
    for p in paths:
        if len(p) > 200 or p.startswith((":", "/", "-")) or ".." in p.split("/"):
            raise HTTPException(status_code=400, detail=f"not a plain repo path: {p!r}")
    return review.Scope(
        kind=body.scope,
        n=body.n,
        commit=body.commit,
        uncommitted=body.uncommitted,
        paths=paths,
    )


class FolderStartBody(StartBody):
    path: str


@router.post("/review/folder")
def start_folder_review(body: FolderStartBody):
    folder = _folder(body.path)
    key = review.folder_key(folder)
    try:
        job = review.start(
            key,
            folder,
            None,
            body.note,
            body.reviewer or review.DEFAULT_REVIEWER,
            _scope(body),
            run_checks=body.run_checks,
            folder=folder,
        )
    except review.ReviewError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    return {"job": review.as_dict(job)}


class FolderSendBody(BaseModel):
    path: str
    session: str


@router.post("/review/folder/send")
def send_folder_review(body: FolderSendBody):
    """Hand a folder review to the session the user chose."""
    return _hand_back(review.folder_key(_folder(body.path)), body.session)


class FolderBody(BaseModel):
    path: str


@router.post("/review/folder/dismiss")
def dismiss_folder_review(body: FolderBody):
    key = review.folder_key(_folder(body.path))
    job = review.get(key)
    if job and job.state != "running":
        review.mark(key, "dismissed")
    return {"job": review.as_dict(review.get(key))}
