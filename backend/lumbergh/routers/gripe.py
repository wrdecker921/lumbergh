"""The gripe button's endpoints (see lumbergh.gripe)."""

import hashlib
import json
import os
import re
import threading
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from lumbergh import gripe
from lumbergh.caller import only_nearby

# Every endpoint here: a gripe may start a worker by itself, so who sends one matters.
router = APIRouter(prefix="/api/gripe", tags=["gripe"], dependencies=[Depends(only_nearby)])
_ID = re.compile(r"[0-9]{8}-[0-9]{6}-[0-9a-f]{4}")


@router.get("")
def gripe_status():
    """Whether this machine has the gripe button, and how many gripes wait to be sent."""
    cfg = gripe.config()
    return {
        "enabled": cfg is not None,
        "pending": gripe.pending() if cfg else 0,
        # The gripe flow runs here (gripes are filed on this machine): the Gripes view.
        "local": bool(cfg and cfg.get("mode") == "local"),
        # How many wait for Billy: the number on the header's Gripes button. In the one answer
        # every page asks for anyway.
        "needs": _needs(cfg),
    }


def _needs(cfg: dict | None) -> int:
    if not cfg or cfg.get("mode") != "local":
        return 0
    waiting = ("new", "ready_to_try", "needs_a_look")
    return sum(r["status"] in waiting for r in _rows(_local_inbox()))


@router.post("")
def send_gripe(
    note: Annotated[str, Form()] = "",
    page: Annotated[str, Form()] = "",
    images: list[UploadFile] | None = None,
):
    """Save the gripe, then try to send it and anything else still waiting.

    A sync handler on purpose: saving and sending run in the threadpool, never on the
    event loop (CLAUDE.md, "Debugging Event Loop Lag")."""
    cfg = gripe.config()
    if cfg is None:
        raise HTTPException(status_code=404, detail="the gripe button is off on this machine")
    files = images or []
    if len(files) > gripe.MAX_IMAGES:
        raise HTTPException(status_code=400, detail=f"at most {gripe.MAX_IMAGES} pictures")
    data = [f.file.read(gripe.MAX_IMAGE_BYTES + 1) for f in files]
    try:
        gid = gripe.save(note, page, data, cfg)
    except gripe.GripeError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    result = gripe.send_pending()
    if (gripe.refused_dir() / gid).is_dir():  # by this request's send or another's
        why = (gripe.refused_dir() / gid / "refused.txt").read_text().strip()
        raise HTTPException(status_code=422, detail=f"the desktop turned it down: {why}")
    return {
        "id": gid,
        # Another request's send may have taken this gripe along: what counts is that
        # it has left the outbox.
        "sent": not (gripe.outbox() / gid).exists(),
        "waiting": len(result["waiting"]),
    }


_RECORD_FIELDS = (
    "id",
    "title",
    "size",
    "status",
    "ticket",
    "branch",
    "worktree",
    "session",
    "merges",
    "summary",
    "how_to_check",
    "why",
    "created",
    "updated",
    "merged_at",
    "kept_at",
    "dropped_at",
    "shipped_at",
)
_TICKET_MAX = 20_000
_IMAGE_NAME = re.compile(r"img-[0-9]{1,2}\.(png|jpg|webp)")
_MEDIA = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}
_CHOICES = ("undo", "keep", "unkeep", "drop")


@router.get("/list")
def list_gripes():
    """Every gripe's record from the gripe flow (local/friction/lb-gripe-land), newest first.

    The data behind the gripe todos, for any other view of them. Read-only; text the
    worker wrote is plain and already cut short by the flow."""
    inbox = _local_inbox()
    return {"gripes": _rows(inbox), "version": _version(inbox)}


def _rows(inbox: Path) -> list[dict]:
    rows = []
    for path in sorted((inbox / ".state").glob("*.json"), reverse=True):
        if not _ID.fullmatch(path.stem):
            continue
        try:
            record = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(record, dict):
            row = {k: record.get(k) for k in _RECORD_FIELDS}
            row["in_dev"] = bool(record.get("merges"))
            if _waits_for_test(inbox, path.stem, record):
                row["status"] = "waiting"
                if record.get("status") == "needs_a_look":
                    row["why"] = None  # that was about the version before this one
            if record.get("status") == "new":
                # In line to start by itself, or held for Billy's Launch: and why. Something
                # new (a feature) is always held, in a group of its own.
                row["why"] = record.get("queued") or record.get("held")
                if record.get("queued"):
                    row["status"] = "queued"
                elif record.get("feature"):
                    row["status"] = "feature"
            rows.append(row)
    return rows


def _waits_for_test(inbox: Path, gid: str, record: dict) -> bool:
    """The worker wrote a result the flow has not taken in yet: finished, not tested. Same
    rule as lb-gripe-land's waits_for_test, read here so the view shows it at once."""
    try:
        written = (inbox / "results" / f"{gid}.json").stat().st_mtime
    except OSError:
        return False
    seen = record.get("result_seen")
    if record.get("status") == "needs_a_look":
        return bool(seen) and written != seen and not record.get("merges")
    return record.get("status") == "working" and written != seen


@router.get("/version")
def gripes_version():
    """A cheap change signal for the Gripes view: it refetches the list when this moves."""
    return {"version": _version(_local_inbox())}


def _version(inbox: Path) -> str:
    stamps = []
    for sub in (".state", "requests", "results", "tickets"):
        try:
            entries = list(os.scandir(inbox / sub))
        except OSError:
            continue
        for e in entries:
            try:
                stamps.append(f"{sub}/{e.name}:{e.stat().st_mtime_ns}")
            except OSError:
                continue
    return hashlib.sha1("\n".join(sorted(stamps)).encode()).hexdigest()[:16]


def _local_inbox() -> Path:
    cfg = gripe.config()
    if cfg is None or cfg.get("mode") != "local":
        raise HTTPException(status_code=404, detail="no gripe flow on this machine")
    return Path(cfg["inbox"]).expanduser().parent


def _known(gid: str) -> Path:
    """The local inbox, if ``gid`` is a gripe with a ticket there; 404 otherwise."""
    inbox = _local_inbox()
    if not _ID.fullmatch(gid) or not (inbox / "tickets" / f"{gid}.md").is_file():
        raise HTTPException(status_code=404, detail="no such gripe")
    return inbox


@router.get("/{gid}/detail")
def gripe_detail(gid: str):
    """For an expanded row: the ticket, and Billy's own gripe (its note, the page it was
    sent from, its pictures). All of it is untrusted text, for showing as plain text."""
    inbox = _known(gid)
    try:
        ticket = (inbox / "tickets" / f"{gid}.md").read_text(errors="replace")[:_TICKET_MAX]
    except OSError:
        ticket = None
    note = page = None
    images: list[str] = []
    try:
        doc = json.loads((_filed(gid) / "gripe.json").read_text())
    except (OSError, ValueError, HTTPException):
        doc = None
    if isinstance(doc, dict):
        note = doc.get("note") if isinstance(doc.get("note"), str) else None
        page = doc.get("page") if isinstance(doc.get("page"), str) else None
        attached = doc.get("attachments")
        listed = attached if isinstance(attached, list) else []
        images = [n for n in listed if isinstance(n, str) and _IMAGE_NAME.fullmatch(n)]
    return {"ticket": ticket, "note": note, "page": page, "images": images}


@router.get("/{gid}/image/{name}")
def gripe_image(gid: str, name: str):
    """One of a gripe's own pictures, from its own folder only, served by its content."""
    _known(gid)
    if not _IMAGE_NAME.fullmatch(name):  # before the name touches any path
        raise HTTPException(status_code=404, detail="no such picture")
    folder = _filed(gid)
    path = (folder / name).resolve()
    if not path.is_relative_to(folder.resolve()) or not path.is_file():
        raise HTTPException(status_code=404, detail="no such picture")
    with path.open("rb") as f:
        kind = gripe.image_kind(f.read(16))
    if kind is None:
        raise HTTPException(status_code=404, detail="not a picture")
    return FileResponse(path, media_type=_MEDIA[kind], headers={"Cache-Control": "private"})


def _filed(gid: str) -> Path:
    """Where the gripe as Billy sent it was filed (the gripe config's inbox)."""
    cfg = gripe.config()
    if cfg is None or cfg.get("mode") != "local":
        raise HTTPException(status_code=404, detail="no gripe flow on this machine")
    return Path(cfg["inbox"]).expanduser() / gid


_launching: set[str] = set()
_launching_guard = threading.Lock()


class LaunchBody(BaseModel):
    # The session whose page asks: its backlog is looked at first.
    session: str | None = None


@router.post("/{gid}/launch")
def launch_gripe(gid: str, body: LaunchBody | None = None):
    """Start a worker on a gripe, from its todo, exactly as launching the todo does.

    Sync on purpose, like the todo launch it calls (the spawn blocks for seconds). Billy and
    the gripe flow may both ask at the same moment: one worker per gripe."""
    from lumbergh.routers import sessions

    inbox = _known(gid)
    with _launching_guard:
        if gid in _launching:
            raise HTTPException(status_code=409, detail="it is already starting")
        _launching.add(gid)
    try:
        if any(re.fullmatch(rf"gripe-{gid}(-\d+)?", n) for n in sessions.get_live_sessions()):
            raise HTTPException(status_code=409, detail="a worker is already on it")
        return _launch(gid, inbox, body.session if body else None)
    finally:
        with _launching_guard:
            _launching.discard(gid)


def _launch(gid: str, inbox: Path, session: str | None):
    from lumbergh import todos as todo_store
    from lumbergh.routers import sessions
    from lumbergh.routers.bill import _has_line

    line = f"Ticket: {inbox / 'tickets' / f'{gid}.md'}"
    names = list(sessions.get_stored_sessions())
    first = session if session in names else None
    seen: set[int] = set()  # project databases already looked in (one per repo, cached)
    for name in ([first] if first else []) + names:
        try:
            db = sessions.get_project_db(sessions.get_session_workdir(name))
        except (HTTPException, OSError):  # a session without a usable folder is skipped
            continue
        if id(db) in seen:
            continue
        seen.add(id(db))
        rows = todo_store.load(db.table("todos"))
        todo = next((t for t in rows if _has_line(t.get("description"), line)), None)
        if todo is not None:
            return sessions.launch_session_todo(name, str(todo["id"]))
    raise HTTPException(
        status_code=409, detail="its todo is not written yet; try again in a minute"
    )


@router.post("/{gid}/{choice}")
def choose(gid: str, choice: str):
    """Ask the gripe flow for Undo, Keep, Un-keep or Drop.

    Only drops a request file next to the inbox; local/friction/lb-gripe-land does the work
    (the git work for Undo) on its next pass, which the file starts at once."""
    if choice not in _CHOICES:
        raise HTTPException(status_code=404, detail="no such action")
    inbox = _known(gid)
    requests = inbox / "requests"
    requests.mkdir(parents=True, exist_ok=True)
    (requests / f"{gid}.{choice}").touch()
    return {"requested": True}
