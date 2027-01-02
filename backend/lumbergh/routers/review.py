"""Review changes: start a second-opinion review of a session and hand it back (see
lumbergh.review). Every endpoint is a sync def: they run git and tmux."""

import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, ValidationError

from lumbergh import (
    agent_restart,
    caller,
    comms,
    hook_state,
    review,
    review_answer,
    review_auto,
    review_change,
    review_checks,
    review_events,
    review_loop,
    review_pr,
    review_prs,
    review_queue,
    review_repos,
    usage,
)
from lumbergh.idle_detector import SessionState
from lumbergh.idle_monitor import idle_monitor, tmux_ref
from lumbergh.routers.sessions import _check_launch, get_session_workdir, get_stored_sessions
from lumbergh.tmux_pty import send_text

router = APIRouter(prefix="/api", tags=["review"])


@router.get("/sessions/{name}/review")
def review_status(name: str):
    try:
        workdir = str(get_session_workdir(name))
    except HTTPException:
        workdir = None
    try:  # a session's folder need not be a repo (remote-control lives in ~/projects)
        commits = review.recent_commits(workdir) if workdir else []
    except review.ReviewError:
        commits = []
    checks = [c.label for c in review_checks.detect(workdir)] if workdir else []
    # What this row shows: the session's own review, or a newer one of a worktree that was
    # started from this row (the session built it there, so it gets the review).
    key, job, folder = name, review.get(name), None
    mine = review.owned(name)
    if mine and (job is None or mine[1].started_at > job.started_at):
        key, job = mine
        folder = job.folder
    try:
        main = review.main_base(workdir) if workdir else None
    except review.ReviewError:
        main = None
    return {
        "checks": checks,
        "gate": review_checks.stated_gate(workdir) if workdir else None,
        "mainBase": main,
        "recentCommits": commits,
        "job": review.as_dict(job),
        "folder": folder,
        "busy": review.busy(),
        "reviewers": {k: v["label"] for k, v in review.reviewers().items()},
        "default": review.DEFAULT_REVIEWER,
        "lastReviewed": review.last_reviewed(name),
        "loop": _loop_view(key),
        "worktrees": _unowned_worktrees(workdir) if workdir else [],
        "pr": review_pr.summary(review_pr.find(workdir)) if workdir else None,
        "prMoved": _pr_moved(workdir, job),
    }


def _loop_view(key: str) -> dict | None:
    """A loop with what its card needs to ask Billy: what is open, and where the diff is."""
    loop = review_loop.get(key)
    if loop is None:
        return None
    needs_cap, cap_used, problem = None, False, None
    here = loop.state != "running" and Path(loop.workdir).is_dir()
    try:
        here = here and (not loop.change or review_change.is_of(loop.change, loop.workdir))
        if here and (review_loop.waits_for_billy(loop) or review_loop.parked(loop)):
            needs_cap = review_answer.needs_cap(loop)
            cap_used = review_answer.cap_used(loop)
    except Exception as e:  # its record can't be read: the panel still opens, and says so
        problem = f"the change's record can't be read, so no answer can be kept ({e})"
    waits = here and review_loop.waits_for_billy(loop)
    parked = here and review_loop.parked(loop)
    asks = review_loop.ask(loop) if waits else None
    return {
        **(review_loop.as_dict(loop) or {}),
        "asks": f"{asks}; {problem}" if asks and problem else asks,
        "parked": parked,
        "needs_cap": needs_cap,
        "cap_used": cap_used,
        "open": review_loop.open_brief(loop) if loop.state != "running" else [],
        "diff": review_loop.diff_link(loop),
    }


def _pr_moved(workdir: str | None, job) -> dict | None:
    """A PR review whose PR has new commits since: reviewed vs current head."""
    if not (workdir and job and job.pr and job.head):
        return None
    return review_prs.moved(job.head, review_prs.head_now(workdir, job.pr))


def _unowned_worktrees(workdir: str) -> list[dict]:
    """The repo's other worktrees that no session works in (those have their own row)."""
    taken = set()
    for s in get_stored_sessions().values():
        if s.get("workdir"):
            taken.add(str(Path(s["workdir"]).expanduser().resolve()))
    return [w for w in review.worktrees(workdir) if str(Path(w["path"]).resolve()) not in taken]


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
    _no_loop(name)
    workdir = get_session_workdir(name)
    review_prs.prune(name)  # this review replaces the row's finished PR review
    # The goal is the branch's open PR if it has one, else the commit messages - never
    # the session's latest reply, which is often about something unrelated (kricanovo's
    # review got a household to-do list).
    goal = review_pr.goal(review_pr.find(str(workdir)))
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


def _hand_back(key: str, session: str, prompt: str | None = None, answering: bool = False):
    """Type the hand-back line for review ``key`` into ``session`` (one with Claude
    running, idle). The line points at the saved review; nothing else is typed. A review
    loop passes its own line (fix what you confirm) as ``prompt``. ``answering``: it carries
    Billy's answer, so a session that ended its turn by asking him may take it too."""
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
    state = idle_monitor.get_state(session)
    asked = answering and state is SessionState.BLOCKED and hook_state.asked_in_reply(session)
    if state is not SessionState.IDLE and not asked:
        raise _NotIdle(session, state)
    line = prompt or review.handback_prompt(job.path, pr=job.pr, folder=job.folder)
    if not send_text(tmux_ref(session), line):
        raise HTTPException(status_code=500, detail=f"could not type into {session}")
    idle_monitor.note_input(session)
    job.sent_mode = review.mode_of(line)
    if key != session:
        job.sent_to = session
    review.mark(key, "sent", by_hand=prompt is None)
    usage.session_sent(session, "button" if prompt is None else "script")
    return {"job": review.as_dict(job)}


class _NotIdle(HTTPException):
    """A send refused because the session is not idle, saying what it is waiting for."""

    def __init__(self, session: str, state: SessionState):
        if state is SessionState.BLOCKED:
            # Often the last review's NEEDS FROM BILLY list, but a permission prompt too.
            why = (
                f"{session} is still waiting on your answer, to its last reply or to a prompt. "
                "Reply there, or /clear it if you are done with that, then send again."
            )
        elif state is SessionState.WORKING:
            why = f"{session} is still working. Send again when it finishes."
        else:
            why = f"{session} is not idle ({state.value}). Check its terminal, then send again."
        super().__init__(status_code=409, detail=why)


def _loop_hand_back(key: str, session: str, prompt: str) -> None:
    loop = review_loop.get(key)
    try:
        _hand_back(key, session, prompt, answering=bool(loop and loop.answering))
    except _NotIdle as e:
        raise review_loop.NotIdleError(str(e.detail)) from e
    except HTTPException as e:
        raise review_loop.LoopError(str(e.detail)) from e
    run_id = loop.rounds[-1].get("run_id") if loop and loop.rounds else None
    if run_id:  # the feed shows the review going to its session
        comms.record(f"{review_events.SENDER}{run_id}", session)


def _no_loop(key: str) -> None:
    if review_loop.running(key):
        raise HTTPException(status_code=409, detail="a review loop is running here; stop it first")


@router.post("/sessions/{name}/review/send")
def send_review(name: str):
    """Hand the finished review to the session: one line pointing at the saved file."""
    _no_loop(name)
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


@router.get("/review/busy")
def review_busy():
    """Is any review or review loop in flight, of a session, a folder or a pull request (the queue's too)?
    What a tool asks before restarting this backend (local/friction/lb-gripe-land)."""
    return {
        "busy": review.busy() or review_queue.running(),
        "loop": review_loop.any_running(),
    }


class LaunchBody(BaseModel):
    path: str = Field(max_length=4096)


@router.post("/review/launch-check")
def launch_check(body: LaunchBody):
    """A script is about to type `claude --continue` in this folder (lumbergh.launch_check).
    409 while that could pick up a loop reviewer's conversation, as for every start here."""
    _check_launch(str(Path(body.path).expanduser().resolve()), "claude --continue")
    return {"ok": True}


@router.get("/review/repos")
def review_repo_settings(session: str | None = None, path: str | None = None):
    """The per-repo review settings (lumbergh.review_repos): every repo in the file, what
    is wrong with it, what the dialogs offer, and with ``session`` or ``path`` (a git folder)
    the ones that repo gets."""
    repos, problems, usable = review_repos.load()
    out = {
        "file": str(review_repos.config_file()),
        "problems": problems,
        "defaults": review_repos.DEFAULTS,
        "repos": repos,
        "usable": usable,
        "brands": review_repos.brands(),
        "max_rounds": review_loop.MAX_ROUNDS,
    }
    if session or path:
        repo = _settings_repo(session, path)
        out |= {"repo": repo, "settings": repos.get(repo, review_repos.DEFAULTS)}
    return out


def _settings_repo(session: str | None, path: str | None) -> str:
    return review_repos.repo_of(_folder(path or str(get_session_workdir(session or ""))))


class RepoSettingsBody(BaseModel):
    session: str | None = None
    path: str | None = None
    settings: dict[str, Any]


@router.put("/review/repos")
def save_repo_settings(body: RepoSettingsBody, request: Request):
    """Billy, from Lumbergh's page: they decide what gets reviewed and what it may cost."""
    if not (caller.from_own_page(request) and caller.is_nearby(request)):
        why = (
            "review settings are only changed on Lumbergh's page, on this machine or over Tailscale"
        )
        raise HTTPException(status_code=403, detail=why)
    if not (body.session or body.path):
        raise HTTPException(status_code=400, detail="say which repo: a session or a path")
    repo = _settings_repo(body.session, body.path)
    try:
        return {"repo": repo, "settings": review_repos.save(repo, body.settings)}
    except review_repos.SettingsError as e:
        raise HTTPException(status_code=e.status, detail=str(e)) from e


@router.get("/review/folder")
def folder_status(path: str):
    folder = _folder(path)
    key = review.folder_key(folder)
    return {
        "job": review.as_dict(review.get(key)),
        "busy": review.busy(),
        "checks": [c.label for c in review_checks.detect(folder)],
        "gate": review_checks.stated_gate(folder),
        "mainBase": review.main_base(folder),
        "recentCommits": review.recent_commits(folder),
        "lastReviewed": review.last_reviewed(key),
        "loop": _loop_view(key),
        "pr": review_pr.summary(review_pr.find(folder)),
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


def _preview(workdir: str, key: str, body: StartBody) -> dict:
    try:
        return review.scope_counts(workdir, key, _scope(body))
    except review.ReviewError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e


def _preview_body(
    scope: str = "auto",
    n: int | None = None,
    commit: str | None = None,
    uncommitted: bool = True,
    paths: Annotated[list[str] | None, Query()] = None,
) -> StartBody:
    try:
        return StartBody(
            scope=scope, n=n, commit=commit, uncommitted=uncommitted, paths=paths or []
        )
    except ValidationError as e:  # the same limits as a start, as a 400 rather than a 500
        raise HTTPException(status_code=400, detail="scope out of range") from e


@router.get("/sessions/{name}/review/preview")
def preview_review(name: str, body: Annotated[StartBody, Depends(_preview_body)]):
    """How many commits and files a review with this scope covers, before it starts."""
    return _preview(str(get_session_workdir(name)), name, body)


class FolderStartBody(StartBody):
    path: str
    # Started from this session's row: it is the one that built the change there.
    owner: str | None = Field(default=None, max_length=200)


@router.post("/review/folder")
def start_folder_review(body: FolderStartBody):
    folder = _folder(body.path)
    key = review.folder_key(folder)
    _no_loop(key)
    try:
        job = review.start(
            key,
            folder,
            review_pr.goal(review_pr.find(folder)),
            body.note,
            body.reviewer or review.DEFAULT_REVIEWER,
            _scope(body),
            run_checks=body.run_checks,
            folder=folder,
            owner=body.owner,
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
    key = review.folder_key(_folder(body.path))
    _no_loop(key)
    return _hand_back(key, body.session)


class FolderBody(BaseModel):
    path: str


@router.get("/review/folder/preview")
def preview_folder_review(path: str, body: Annotated[StartBody, Depends(_preview_body)]):
    folder = _folder(path)
    return _preview(folder, review.folder_key(folder), body)


@router.post("/review/folder/dismiss")
def dismiss_folder_review(body: FolderBody):
    # A known review needs no live folder: a pull request's throwaway copy is removed
    # once the session answers, and Dismiss must still work then.
    key = review.folder_key(body.path)
    if review.get(key) is None:
        key = review.folder_key(_folder(body.path))
    job = review.get(key)
    if job and job.state != "running":
        review.mark(key, "dismissed")
        if job.pr:
            review_prs.remove_checkout(job.folder)
    return {"job": review.as_dict(review.get(key))}


# Review loops (lumbergh.review_loop): review, the session fixes what it confirms, review
# again, until ship or a limit. Never pushes or ships.


class LoopBody(StartBody):
    max_rounds: int = 2
    cost_limit: float = review_loop.DEFAULT_COST


def _start_loop(key: str, workdir: str, session: str, body: LoopBody, folder: str | None):
    _no_loop(key)
    if review.busy():
        raise HTTPException(status_code=409, detail="another review is running; one at a time")
    if session not in idle_monitor.live_targets():
        raise HTTPException(status_code=404, detail=f"no live session named {session}")
    reviewer = body.reviewer or review.DEFAULT_REVIEWER
    wants, _usable = review_repos.of(review_repos.repo_of(workdir))
    loop = review_loop.Loop(
        key=key,
        workdir=workdir,
        session=session,
        max_rounds=body.max_rounds,
        cost_limit=body.cost_limit,
        reviewer=reviewer,
        model=wants["model"] if wants["reviewer"] == reviewer else None,
        folder=folder,
        rounds_each=body.max_rounds,
    )
    waiting = review_loop.get(key)
    asked = bool(waiting and review_loop.waits_for_billy(waiting))
    waited = review_answer._waited(waiting) if waiting and asked else None
    try:
        review_loop.start(loop, review_auto.ports_for(loop), _scope(body))
    except review_loop.LoopError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    if asked:
        # Starting another by hand is his answer to the one that waited: kept as such.
        with review_change.edit(workdir) as change:
            change.answers.append(
                {
                    "answer": "go",
                    "note": "started a new loop from the Review dialog",
                    "by": "Billy",
                    "from": "card",
                    "at": datetime.now(tz=UTC).isoformat(),
                    "session": session,
                }
            )
        review_events.answered(session, change.branch, "go", change.key, waited)
    return {"loop": review_loop.as_dict(loop)}


@router.post("/sessions/{name}/review/loop")
def start_loop(name: str, body: LoopBody):
    return _start_loop(name, str(get_session_workdir(name)), name, body, None)


@router.post("/sessions/{name}/review/loop/stop")
def stop_loop(name: str):
    return {"stopping": review_loop.request_stop(name)}


class FolderLoopBody(LoopBody):
    path: str
    session: str


@router.post("/review/folder/loop")
def start_folder_loop(body: FolderLoopBody):
    folder = _folder(body.path)
    return _start_loop(review.folder_key(folder), folder, body.session, body, folder)


@router.post("/review/folder/loop/stop")
def stop_folder_loop(body: FolderBody):
    return {"stopping": review_loop.request_stop(review.folder_key(_folder(body.path)))}


# The pull-request inbox (lumbergh.review_prs): the repo's open PRs, waiting-on-you
# first; review one in a throwaway checkout, owned by this session's row.


@router.get("/sessions/{name}/prs")
def pull_requests(name: str, refresh: bool = False, any_age: bool = False):
    return review_prs.with_reviews(
        review_prs.inbox(str(get_session_workdir(name)), refresh=refresh, any_age=any_age)
    )


@router.get("/sessions/{name}/prs/{number}/reviewed")
def saved_pr_review(name: str, number: int):
    found = review_prs.saved_review(str(get_session_workdir(name)), number)
    if not found:
        raise HTTPException(status_code=404, detail=f"no saved review of #{number}")
    return found


# The PR queue (lumbergh.review_queue): both steps for several PRs, ahead of the user.


class QueuedPr(BaseModel):
    number: int = Field(gt=0)
    title: str = Field(default="", max_length=500)
    run_checks: bool = False


class QueueBody(BaseModel):
    prs: list[QueuedPr] = Field(min_length=1, max_length=50)


@router.get("/sessions/{name}/prs/queue")
def pr_queue(name: str):
    return {"items": review_queue.rows(str(get_session_workdir(name)))}


@router.post("/sessions/{name}/prs/queue")
def queue_prs(name: str, body: QueueBody):
    workdir = str(get_session_workdir(name))
    provider = (get_stored_sessions().get(name) or {}).get("agent_provider")
    problem = review_queue.add(workdir, [p.model_dump() for p in body.prs], provider)
    return {"items": review_queue.rows(workdir), "problem": problem}


@router.post("/sessions/{name}/prs/queue/{number}/{action}")
def queue_action(name: str, number: int, action: Literal["retry", "done"]):
    # Asked from the PR's own session, its folder says nothing once the row is gone.
    workdir = review_queue.repo_of(str(get_session_workdir(name)))
    try:
        (review_queue.retry if action == "retry" else review_queue.finish)(workdir, number)
    except review.ReviewError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    return {"items": review_queue.rows(workdir)}
