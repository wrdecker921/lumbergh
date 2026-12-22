"""The gripe button's endpoints (see lumbergh.gripe)."""

import hashlib
import json
import os
import re
import subprocess
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from lumbergh import gripe, linear, usage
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
        # Still here, to be sent when the desktop answers; and why one was turned down lately.
        "pending": gripe.pending() if cfg else 0,
        "refused": gripe.turned_down() if cfg and cfg["mode"] == "ssh" else None,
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
    usage.record("gripe.sent", about=gid, pictures=len(data))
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
_SENDER = re.compile(r"laptop(?:-[a-z0-9]{1,12})?")  # the receiver's word for another machine
_IMAGE_NAME = re.compile(r"img-[0-9]{1,2}\.(png|jpg|webp)")
_MEDIA = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}
_CHOICES = ("undo", "keep", "keep_first", "unkeep", "drop", "merge")
# About one held version: the page says which, and the flow checks it is still that one.
_ABOUT = ("merge", "keep_first")
# Asked for later, these call off a Merge that has not happened yet.
_INSTEAD = ("keep_first", "undo", "drop")


@router.get("/list")
def list_gripes():
    """Every gripe's record from the gripe flow (local/friction/lb-gripe-land), newest first.

    The data behind the gripe todos, for any other view of them. Read-only; text the
    worker wrote is plain and already cut short by the flow."""
    inbox = _local_inbox()
    version = _version(inbox)  # first: a change while the rows are read is then seen next time
    return {"gripes": _rows(inbox), "version": version, "linear": _linear_ready()}


def _linear_where() -> dict | None:
    """Where features are filed: ``"linear": {"team_id", "project_id", "state_id"}`` in the
    gripe config, or None (no button)."""
    where = (gripe.config() or {}).get("linear")
    if not isinstance(where, dict) or not isinstance(where.get("team_id"), str):
        return None
    return where


def _linear_ready() -> dict | None:
    """For the button: None, no button; else what still has to be set up, if anything."""
    return {"problem": linear.key_problem()} if _linear_where() else None


def look() -> None:
    """Read the gripes once, for the usage log (no-op where they are not worked on)."""
    cfg = gripe.config()
    if cfg and cfg.get("mode") == "local":
        _rows(_local_inbox())


def _rows(inbox: Path) -> list[dict]:
    rows = []
    started = {}  # by itself, or by his Launch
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
            sender = str(record.get("from") or "")
            row["sender"] = sender if _SENDER.fullmatch(sender) else None
            parent = str(record.get("split_from") or "")
            row["split_from"] = parent if _ID.fullmatch(parent) else None
            row["second"] = _second(record.get("second"))
            row["version"] = record.get("landed_head")  # what is in dev, for his Keep
            row["merging"] = (inbox / "requests" / f"{path.stem}.merge").exists()
            row["left_out"] = _left_out(record.get("left_out"))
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
            _add_linear(row, _sent_to_linear(inbox, path.stem))
            started[row["id"]] = bool(record.get("auto"))
            rows.append(row)
    usage.gripe_rows([{**r, "auto": started[r["id"]]} for r in rows])
    return rows


def _second(held: object) -> dict | None:
    """The version that waits, maybe behind one in dev: which, and may his Merge take it in?"""
    if not isinstance(held, dict) or not isinstance(held.get("head"), str):
        return None
    return {"merge": held.get("merge") is True, "head": held["head"]}


def _left_out(second: object) -> str | None:
    """The branch of a second version he kept the first over."""
    return str(second.get("branch") or "") or None if isinstance(second, dict) else None


def _sent_to_linear(inbox: Path, gid: str) -> dict:
    """How sending this gripe to Linear went (.state/<id>.linear), {} if it never was. A file
    of its own: the record belongs to lb-gripe-land, which takes it in from here."""
    try:
        sent = json.loads((inbox / ".state" / f"{gid}.linear").read_text())
    except (OSError, ValueError):
        return {}
    return sent if isinstance(sent, dict) else {}


def _add_linear(row: dict, sent: dict) -> None:
    if row["status"] == "feature" and sent.get("state") == "filed":
        row["status"] = "in_linear"  # at once, before lb-gripe-land's next pass
    if row["status"] == "in_linear":
        row["why"] = None
        row["linear_id"], row["linear_url"] = sent.get("id"), sent.get("url")
        row["linear_at"] = sent.get("at")
    elif row["status"] == "feature" and sent.get("state") == "failed":
        row["why"] = f"Not sent to Linear: {sent.get('why')}"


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


_sending = threading.Lock()


@contextmanager
def _claim(inbox: Path, what: str, wait: bool = False) -> Iterator[bool]:
    """Hold ``what`` against every Lumbergh on this machine: prod and the dev sandbox share
    one set of gripes, and a lock in memory only holds within one of them. Yields False if
    another has it. Let go by itself if this process dies."""
    import fcntl  # only where gripes are filed, never on Windows

    (inbox / ".state").mkdir(exist_ok=True)
    with (inbox / ".state" / f"{what}.lock").open("w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except BlockingIOError:
            yield False
            return
        yield True


@router.post("/{gid}/linear")
def send_to_linear(gid: str):
    """File a feature in Linear, because Billy pressed the button; nothing else calls this.

    Sync on purpose (the call takes a moment). Once per gripe: it is marked as being sent
    before the call, and every try carries the same issue id."""
    inbox = _known(gid)
    where = _linear_where()
    if where is None:
        raise HTTPException(status_code=404, detail="no Linear team is set for gripes here")
    # One at a time; a second press waits here, then finds it filed.
    with (
        _sending,
        _claim(inbox, "linear", wait=True),
        _claim(inbox, f"{gid}.launch") as not_launching,
    ):
        row = next((r for r in _rows(inbox) if r["id"] == gid), None)
        sent = _sent_to_linear(inbox, gid)
        if row and row["status"] == "in_linear":
            return {"id": sent.get("id"), "url": sent.get("url")}
        if not row or row["status"] != "feature":
            raise HTTPException(status_code=409, detail="only a feature goes to Linear")
        if not not_launching or gid in _launching or _has_worker(gid):
            raise HTTPException(status_code=409, detail="a worker is already on it")
        if problem := linear.key_problem():
            raise HTTPException(status_code=409, detail=problem)
        issue = str(sent.get("uuid") or uuid.uuid4())
        mine = {"uuid": issue, "at": time.time()}
        _keep_linear(inbox, gid, {**mine, "state": "sending"})
        title, description = _issue_text(gid, str(row["title"] or ""))
        try:
            number, url = linear.create(where, issue, title, description, retry=bool(sent))
        except linear.LinearError as e:
            _keep_linear(inbox, gid, {**mine, "state": "failed", "why": str(e)})
            raise HTTPException(status_code=502, detail=str(e)) from None
        filed = {"state": "filed", "id": number, "url": url, "at": time.time()}
        _keep_linear(inbox, gid, {**mine, **filed})
    return {"id": number, "url": url}


def _keep_linear(inbox: Path, gid: str, sent: dict) -> None:
    path = inbox / ".state" / f"{gid}.linear"
    tmp = path.with_suffix(".linear-tmp")
    tmp.write_text(json.dumps(sent))
    tmp.replace(path)


def _issue_text(gid: str, title: str) -> tuple[str, str]:
    """Title and description: the ticket, then Billy's own words, then where it came from."""
    d = gripe_detail(gid)
    ticket = (d["ticket"] or "").split("\n", 1)
    body = (ticket[1] if len(ticket) > 1 else "").strip()  # its first line is the title
    words = "\n".join(f"> {line}" for line in (d["note"] or "(no words)").splitlines())
    parts = [body, "---", f"**Billy's own words**\n\n{words}"]
    foot = f"Gripe {gid}, sent from {d['page'] or 'an unknown page'}."
    if n := len(d["images"]):
        foot += f" It had {n} picture{'s' if n > 1 else ''}, which stayed on the desktop."
    title = "".join(c for c in " ".join(title.split()) if c.isprintable())[:200]
    return title or f"Gripe {gid}", "\n\n".join([*parts, foot])


_launching: set[str] = set()
_launching_guard = threading.Lock()


@router.post("/{gid}/launch")
def launch_gripe(gid: str):
    """Start a worker on a gripe, exactly as launching its todo does, from its record: the
    todo lives in the dev sandbox's data only, and prod launches gripes too.

    Sync on purpose, like the todo launch (the spawn blocks for seconds). Billy and the gripe
    flow may both ask at the same moment, of different Lumberghs: one worker per gripe."""
    inbox = _known(gid)
    sent = _sent_to_linear(inbox, gid).get("state")
    if sent == "filed" or (sent == "sending" and _linear_busy(inbox)):
        raise HTTPException(status_code=409, detail="it went to Linear")
    with _launching_guard:
        if gid in _launching:
            raise HTTPException(status_code=409, detail="it is already starting")
        _launching.add(gid)
    try:
        with _claim(inbox, f"{gid}.launch") as mine:
            if not mine:
                raise HTTPException(status_code=409, detail="it is already starting")
            if _has_worker(gid):
                raise HTTPException(status_code=409, detail="a worker is already on it")
            if _sent_to_linear(inbox, gid).get("state") == "filed":  # while we got here
                raise HTTPException(status_code=409, detail="it went to Linear")
            return _launch(gid, inbox)
    finally:
        with _launching_guard:
            _launching.discard(gid)


def _linear_busy(inbox: Path) -> bool:
    """Some Lumbergh here is sending a feature to Linear right now."""
    if _sending.locked():
        return True
    with _claim(inbox, "linear") as free:
        return not free


def _has_worker(gid: str) -> bool:
    from lumbergh.routers import sessions

    return any(re.fullmatch(rf"gripe-{gid}(-\d+)?", n) for n in sessions.get_live_sessions())


def _launch(gid: str, inbox: Path):
    from lumbergh import todo_spawn, worktrees
    from lumbergh.routers import bill, sessions

    try:
        title = json.loads((inbox / ".state" / f"{gid}.json").read_text()).get("title")
    except (OSError, ValueError, AttributeError):
        title = None
    if not title:
        raise HTTPException(status_code=409, detail="its ticket is new; try again in a minute")
    todo = {
        "text": f"Gripe: {title}",
        "description": f"Ticket: {inbox / 'tickets' / f'{gid}.md'}",
    }
    taken = set(sessions.get_live_sessions()) | {
        str(e["branch"]) for e in worktrees.all_entries() if e.get("branch")
    }
    return todo_spawn.launch({"workdir": _main_repo()}, todo, taken=taken, spawn=bill.spawn)


def _main_repo() -> str:
    """Lumbergh's main checkout, also when this code runs from a worktree of it (dev): the
    worker then nests under the same session whichever Lumbergh started it."""
    r = subprocess.run(
        ["git", "-C", str(gripe.REPO), "worktree", "list", "--porcelain"],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    first = r.stdout.splitlines()[0] if r.returncode == 0 and r.stdout else ""
    return first.removeprefix("worktree ") or str(gripe.REPO)


class ChooseBody(BaseModel):
    # The version the row showed (its commit): the held one for Merge and "Keep the first", the
    # one in dev for Keep.
    head: str | None = Field(default=None, max_length=64)


@router.post("/{gid}/{choice}")
def choose(gid: str, choice: str, body: ChooseBody | None = None):
    """Ask the gripe flow for Undo, Keep, Un-keep, Drop, Merge or Keep the first.

    Only drops a request file next to the inbox; local/friction/lb-gripe-land does the work
    (the git work for Undo) on its next pass, which the file starts at once."""
    if choice not in _CHOICES:
        raise HTTPException(status_code=404, detail="no such action")
    inbox = _known(gid)
    requests = inbox / "requests"
    requests.mkdir(parents=True, exist_ok=True)
    with _claim(inbox, f"{gid}.choice", wait=True):  # prod and dev may both be asked
        if choice in _ABOUT:
            _check_version(inbox, gid, choice, body.head if body else None)
        if choice == "keep" and body and body.head:
            row = next((r for r in _rows(inbox) if r["id"] == gid), None)
            if row and row["version"] != body.head:
                raise HTTPException(
                    status_code=409, detail="it has a newer version now; look again"
                )
        if choice in _INSTEAD:
            (requests / f"{gid}.merge").unlink(missing_ok=True)
        req = requests / f"{gid}.{choice}"
        if choice in (*_ABOUT, "keep") and body and body.head:
            tmp = inbox / ".state" / f"{gid}.{choice}.tmp"
            tmp.write_text(body.head)
            tmp.replace(req)  # whole or not there: the flow may look at any moment
        else:
            req.touch()
    return {"requested": True}


def _check_version(inbox: Path, gid: str, choice: str, head: str | None) -> None:
    """Refused unless the version that waits is the one his row showed: pressed on a page that
    had not heard yet, it would be about something he never saw."""
    row = next((r for r in _rows(inbox) if r["id"] == gid), None)
    second = row["second"] if row and row["status"] == "needs_a_look" else None
    if not row or not second or (choice == "keep_first" and not row["in_dev"]):
        raise HTTPException(status_code=409, detail="no other version is waiting any more")
    if not head or head != second["head"]:
        raise HTTPException(status_code=409, detail="it has a newer version now; look again")
    if choice == "merge" and not second["merge"]:
        raise HTTPException(status_code=409, detail=str(row.get("why") or "it needs a hand merge"))
