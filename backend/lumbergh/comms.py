"""Who prompted whom: an in-memory, capped log of agent-API sends.

Recorded only when a sender names itself (`as_session` on POST
/api/agent/sessions/{name}/prompt). Never touches disk, so it cannot grow: the
newest MAX_EVENTS survive and a restart starts it empty. The session explorer
reads it to draw sender (→) and receiver (←) arrows.
"""

import time
from collections import deque
from threading import Lock

MAX_EVENTS = 200
WINDOW_SECS = 30 * 60

_events: deque[dict] = deque(maxlen=MAX_EVENTS)
_lock = Lock()


def record(sender: str, receiver: str, now: float | None = None) -> None:
    with _lock:
        _events.append({"from": sender, "to": receiver, "at": time.time() if now is None else now})


def recent(window: float = WINDOW_SECS, now: float | None = None) -> list[dict]:
    cutoff = (time.time() if now is None else now) - window
    with _lock:
        return [dict(e) for e in _events if e["at"] >= cutoff]


def clear() -> None:
    with _lock:
        _events.clear()
