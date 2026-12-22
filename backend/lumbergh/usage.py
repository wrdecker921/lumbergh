"""A count of what is used here: named events and numbers, kept on this machine only.

It answers "what do I use, how often, and who waits for whom". It must never hold what
anything is about: no repo, session, branch or file names, no PR numbers or titles, no text
anybody wrote. That is enforced here, in ``clean()``, whatever the caller passes:

- an event name must be in EVENTS;
- a property must be listed for that event, and be a plain number within its limit, a
  bool, or one of the words listed for it. Anything else is dropped;
- events that belong together share a ``ref``: a keyed hash of what they are about, with a
  random key made on this machine. It says "the same review", never which;
- a backend error's route is the route's template (``/api/sessions/{name}/prs``), checked
  against the app's own list of templates.

To change what is counted, edit EVENTS (and ``frontend/src/utils/track.ts`` for what the page
may send). Recording never blocks or fails a request: it puts a row on a bounded in-memory
queue and a thread writes them in small batches. Off: ``LUMBERGH_USAGE=off`` in
workstation.env. Read it with ``local/lb-usage``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import queue
import re
import secrets
import sqlite3
import sys
import threading
import time
from typing import TYPE_CHECKING

from lumbergh import workstation
from lumbergh.constants import CONFIG_DIR

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from pathlib import Path

logger = logging.getLogger(__name__)

BOOL = "true or false"
ROUTE = "one of the app's own route templates"
SECONDS = 30 * 86400
# What a property may be: BOOL, ROUTE, one of these words, or a number up to this. Keep each
# limit as low as the count can really get, so a number that means something else won't fit.
Kind = str | int | frozenset[str]


def _one_of(*words: str) -> frozenset[str]:
    return frozenset(words)


_KIND = _one_of("claude", "gripe", "upkeep", "worker", "other")
_STATE = _one_of("working", "idle", "blocked", "error", "unknown")
_GRIPE_STEP = _one_of(
    "new",
    "queued",
    "feature",
    "working",
    "waiting",
    "ready_to_try",
    "needs_a_look",
    "kept",
    "dropped",
    "shipped",
    "in_linear",
)
_PASS = _one_of("pr", "session", "folder")

# What the page may send: names only, never a property.
PAGE_EVENTS = (
    "nav.home",
    "nav.session",
    "nav.tab.git",
    "nav.tab.files",
    "nav.tab.prs",
    "nav.tab.todos",
    "nav.tab.prompts",
    "nav.tab.shared",
    "nav.tab.terminal",
    "pr.list",
    "pr.open_github",
    "pr.review",  # the per-row Review button, gone 2026-12-21: kept for the counts it left
    "pr.queue",
    "pr.queue_open",
    "pr.queue_retry",
    "pr.queue_done",
    "pr.reviewed_open",
    "review.open",
    "review.send",
    "review.dismiss",
    "gripe.megaphone",
    "gripe.panel",
    "gripe.press.launch",
    "gripe.press.keep",
    "gripe.press.unkeep",
    "gripe.press.undo",
    "gripe.press.drop",
    "gripe.press.linear",
    "gripe.press.merge",
    "gripe.press.open",
    "error.page",
)

EVENTS: dict[str, dict[str, Kind]] = {
    **{name: {} for name in PAGE_EVENTS},
    # A review: the fresh first pass, then the session's own opinion of it.
    "review.first.start": {"of": _PASS, "checks": BOOL},
    "review.first.end": {
        "of": _PASS,
        "ok": BOOL,
        "seconds": SECONDS,
        "usd": 20,
        "findings": 100,
        "verdict": _one_of("ship", "fix first", "rethink"),
    },
    # by_hand: he pressed Send. queued: the PR queue passed it on, so nobody waited.
    "review.second.start": {"of": _PASS, "by_hand": BOOL, "queued": BOOL},
    "review.second.end": {
        "of": _PASS,
        "confirmed": 100,
        "wrong": 100,
        "unsure": 100,
        "missed": 100,
    },
    "review.closed": {"of": _PASS},
    "gripe.sent": {"pictures": 5},
    "gripe.step": {
        "to": _GRIPE_STEP,
        "size": _one_of("S", "M", "L"),
        "auto": BOOL,
        "waited": SECONDS,
    },
    # He sent something to a session: that it happened, never what.
    "session.sent": {"kind": _KIND, "via": _one_of("terminal", "button", "script")},
    # ``seconds``: how long it had been in the state it left.
    "session.state": {"kind": _KIND, "was": _STATE, "now": _STATE, "seconds": SECONDS},
    "error.backend": {"route": ROUTE, "status": 599, "times": 10_000},
}

KEEP_DAYS = 180
KEEP_ROWS = 200_000
QUEUE_MAX = 2000
BATCH_SECONDS = 1.0
ERROR_WINDOW = 60.0  # one line per route and status a minute, with how many
SENT_GAP = 1.0  # a held or bounced Enter is one submission

_queue: queue.Queue[tuple | None] = queue.Queue(maxsize=QUEUE_MAX)
_routes: set[str] = set()
_route_source: Callable[[], Iterable[str]] = tuple
_last_sent: dict[str, float] = {}
_last_gripes: list[tuple] = []
_thread: threading.Thread | None = None
_lock = threading.Lock()
_complained = False


def path() -> Path:
    return CONFIG_DIR / "usage.sqlite"


def enabled() -> bool:
    return workstation.setting("LUMBERGH_USAGE").lower() not in ("off", "0", "false", "no")


def know_routes(templates: Callable[[], Iterable[str]]) -> None:
    """Where to get the app's route templates: the only text an error may be filed under.
    Asked for by the writing thread, at the first error."""
    global _route_source
    _route_source = templates
    _routes.clear()


def _known_routes() -> set[str]:
    if not _routes:
        _routes.update(_route_source())
    return _routes


def clean(name: object, props: dict | None = None) -> tuple[str, dict] | None:
    """What may be stored of an event: its name and the properties that fit, or None."""
    if not isinstance(name, str) or name not in EVENTS:
        return None
    allowed = EVENTS[name]
    fits = {k: _fit(allowed[k], v) for k, v in (props or {}).items() if k in allowed}
    return name, {k: v for k, v in fits.items() if v is not None}


def _fit(kind: Kind, value: object) -> float | bool | str | None:
    """The value if it is of its kind, else None."""
    if kind == BOOL:
        return value if isinstance(value, bool) else None
    if isinstance(kind, int):
        if isinstance(value, bool) or not isinstance(value, int | float):
            return None
        number = float(value)
        return round(number, 2) if math.isfinite(number) and 0 <= number <= kind else None
    words = _known_routes() if kind == ROUTE else kind
    return value if isinstance(value, str) and value in words else None


def record(name: str, about: str | None = None, at: float | None = None, **props: object) -> None:
    """Count one event. ``about`` (a review's key, a session's name, a gripe's id) is only
    ever hashed. Safe from any thread and from the event loop; never raises, never waits."""
    _put(("event", name, about, at or time.time(), props))


def session_sent(session: str, via: str) -> None:
    """He sent something to a session. On the typing path, so: two dict lookups and a put."""
    now = time.monotonic()
    if now - _last_sent.get(session, -SENT_GAP) < SENT_GAP:
        return
    if len(_last_sent) > 500:
        _last_sent.clear()
    _last_sent[session] = now
    _put(("session", "session.sent", session, time.time(), {"via": via}))


def session_state(session: str, was: str, now: str, seconds: float | None) -> None:
    _put(
        (
            "session",
            "session.state",
            session,
            time.time(),
            {"was": was, "now": now, "seconds": seconds},
        )
    )


def submits(data: str) -> bool:
    """Whether terminal input ends by pressing Enter. Not a paste's own line ends, nor the
    chords that only start a new line."""
    return data.endswith("\r") and not data.endswith(("\x1b\r", "\\\r"))


def backend_error(route: str | None, status: int) -> None:
    _put(("error", "error.backend", None, time.time(), {"route": route, "status": status}))


def gripe_rows(rows: list[dict]) -> None:
    """The gripes as listed now: each whose step changed since last time is an event."""
    seen = [
        (r.get("id"), r.get("status"), r.get("size"), bool(r.get("auto")), _when(r)) for r in rows
    ]
    if seen != _last_gripes:  # asked for every half minute; mostly nothing has moved
        _last_gripes[:] = seen
        _put(("gripes", "gripe.step", None, time.time(), {"rows": seen}))


def _when(row: dict) -> float | None:
    """When a gripe got where it is, if its record says."""
    key = {"kept": "kept_at", "dropped": "dropped_at", "shipped": "shipped_at"}.get(
        str(row.get("status"))
    )
    at = row.get(key) if key else None
    return float(at) if isinstance(at, int | float) else None


def _put(item: tuple) -> None:
    global _thread
    try:
        if not enabled():
            return
        _queue.put_nowait(item)
        if _thread is None or not _thread.is_alive():
            with _lock:
                if _thread is None or not _thread.is_alive():
                    _thread = threading.Thread(target=_write_loop, daemon=True, name="usage-log")
                    _thread.start()
    except queue.Full:
        pass  # better to lose a count than to hold anything up
    except Exception:
        _complain()


def _complain() -> None:
    global _complained
    if not _complained:
        _complained = True
        logger.warning(
            "the usage log cannot be written; nothing else is affected: %r", sys.exc_info()[1]
        )


def flush(timeout: float = 2.0) -> None:
    """Write what is waiting (at shutdown, and in tests)."""
    if _thread is None or not _thread.is_alive():
        return
    try:
        _queue.put(None, timeout=timeout)
        _thread.join(timeout)
    except Exception:
        _complain()


# The writing side: one thread, the only one that touches the file.


def _connect() -> sqlite3.Connection:
    if not path().exists():
        path().parent.mkdir(parents=True, exist_ok=True)
        os.close(os.open(path(), os.O_CREAT | os.O_RDWR, 0o600))
    db = sqlite3.connect(path(), timeout=2)
    db.executescript(
        "CREATE TABLE IF NOT EXISTS events"
        " (at REAL NOT NULL, machine TEXT NOT NULL, name TEXT NOT NULL, ref TEXT, props TEXT);"
        "CREATE INDEX IF NOT EXISTS events_at ON events (at);"
        "CREATE TABLE IF NOT EXISTS gripe_steps (ref TEXT PRIMARY KEY, step TEXT, at REAL);"
    )
    return db


def _key() -> bytes:
    file = CONFIG_DIR / "usage.key"
    try:
        key = file.read_bytes()
    except FileNotFoundError:
        key = secrets.token_bytes(32)
        fd = os.open(file, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(key)
    if len(key) < 16:
        raise ValueError("usage.key is too short")
    return key


def _ref(key: bytes, about: object) -> str | None:
    if not isinstance(about, str) or not about:
        return None
    return hashlib.blake2b(about.encode(), key=key, digest_size=6).hexdigest()


_GRIPE_WORKER = re.compile(r"gripe-\d{8}-\d{6}-[0-9a-f]{4}(-\d+)?")


def _kind_of(session: str) -> str:
    """What sort of session this is, from what Lumbergh stores about it."""
    if _GRIPE_WORKER.fullmatch(session):
        return "gripe"
    from lumbergh.routers.sessions import get_stored_sessions

    meta = get_stored_sessions().get(session)
    if session == "friction" or (meta or {}).get("kind") == "upkeep":
        return "upkeep"
    if not meta:
        return "other"
    return "worker" if meta.get("type") in ("worktree", "pr_review") else "claude"


class _Writer:
    def __init__(self) -> None:
        self.db = _connect()
        self.key = _key()
        self.kinds: dict[str, tuple[float, str]] = {}
        self.errors: dict[tuple, list] = {}
        self.rows = 0
        self.prune()

    def take(self, item: tuple) -> None:
        sort, name, about, at, props = item
        if sort == "gripes":
            self.gripes(props["rows"], at)
        elif sort == "error":
            fits = clean(name, props)
            if fits:
                key = (fits[1].get("route"), fits[1].get("status"))
                self.errors.setdefault(key, [at, 0])[1] += 1
        else:
            if sort == "session":
                props = {**props, "kind": self.kind(about)}
            self.add(name, about, at, props)

    def kind(self, session: str) -> str:
        known = self.kinds.get(session)
        if not known or time.monotonic() - known[0] > 600:
            known = self.kinds[session] = (time.monotonic(), _kind_of(session))
        return known[1]

    def add(self, name: str, about: object, at: float, props: dict) -> None:
        fits = clean(name, props)
        if not fits:
            return
        self.db.execute(
            "INSERT INTO events VALUES (?, ?, ?, ?, ?)",
            (at, workstation.name(), fits[0], _ref(self.key, about), json.dumps(fits[1])),
        )
        self.rows += 1

    def gripes(self, rows: list[tuple], now: float) -> None:
        first = self.db.execute("SELECT 1 FROM gripe_steps LIMIT 1").fetchone() is None
        for gid, step, size, auto, when in rows:
            ref = _ref(self.key, gid)
            if not ref or step not in _GRIPE_STEP:
                continue
            old = self.db.execute(
                "SELECT step, at FROM gripe_steps WHERE ref = ?", (ref,)
            ).fetchone()
            if old and old[0] == step:
                continue
            at = when if when and (not old or when >= old[1]) and when <= now else now
            self.db.execute("INSERT OR REPLACE INTO gripe_steps VALUES (?, ?, ?)", (ref, step, at))
            if first:
                continue  # what was there before counting began is not news
            waited = at - old[1] if old else None
            self.add(
                "gripe.step", gid, at, {"to": step, "size": size, "auto": auto, "waited": waited}
            )

    def write_errors(self, everything: bool = False) -> None:
        now = time.time()
        for key, (since, times) in list(self.errors.items()):
            if everything or now - since >= ERROR_WINDOW:
                del self.errors[key]
                route, status = key
                self.add(
                    "error.backend", None, since, {"route": route, "status": status, "times": times}
                )

    def prune(self) -> None:
        self.db.execute("DELETE FROM events WHERE at < ?", (time.time() - KEEP_DAYS * 86400,))
        self.db.execute(
            "DELETE FROM events WHERE rowid <="
            " (SELECT rowid FROM events ORDER BY rowid DESC LIMIT 1 OFFSET ?)",
            (KEEP_ROWS,),
        )
        self.db.commit()
        self.rows = 0


def _write_loop() -> None:
    try:
        writer = _Writer()
    except Exception:
        _complain()
        _drain()
        return
    try:
        while True:
            batch = _next_batch(writer)
            try:
                for item in batch:
                    if item is not None:
                        writer.take(item)
                writer.write_errors(everything=None in batch)
                writer.db.commit()
                if writer.rows > 5000:
                    writer.prune()
            except Exception:
                _complain()
                writer.db.rollback()
            if None in batch:
                return
    finally:
        writer.db.close()


def _next_batch(writer: _Writer) -> list[tuple | None]:
    """Asleep until something happens (or errors that add up are due), then what came with it."""
    batch: list[tuple | None] = []
    try:
        batch.append(_queue.get(timeout=ERROR_WINDOW if writer.errors else None))
        if batch[0] is not None:
            time.sleep(BATCH_SECONDS)
        while True:
            batch.append(_queue.get_nowait())
    except queue.Empty:
        return batch


def _drain() -> None:
    while True:
        try:
            _queue.get_nowait()
        except queue.Empty:
            return


class CountErrors:
    """ASGI middleware: an answer of 400 or more is counted by its route's template."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def look(message):
            if message["type"] == "http.response.start" and message["status"] >= 400:
                backend_error(getattr(scope.get("route"), "path", None), message["status"])
            await send(message)

        try:
            await self.app(scope, receive, look)
        except Exception:
            backend_error(getattr(scope.get("route"), "path", None), 500)
            raise


def reset() -> None:
    """Stop writing and forget what is in memory (tests)."""
    global _thread, _complained
    flush()
    _drain()
    _thread, _complained = None, False
    _last_gripes.clear()
    _last_sent.clear()
