"""Who prompted whom: an in-memory, capped log of agent-API sends.

Recorded only when a sender names itself (`as_session` on POST
/api/agent/sessions/{name}/prompt). Never touches disk, so it cannot grow: the
newest MAX_EVENTS survive and a restart starts it empty. The session explorer
reads it to draw sender (→) and receiver (←) arrows, and the work feed turns it
into send / send_end events.

A send ends (QUA-348) when the receiver next goes idle after it (the idle monitor
calls end_for_receiver), when the receiver says its stage (`lb stage`), when a
reviewer's END line arrives (end), or when a newer send to the same receiver
supersedes it. Before this, a mark lasted for as long as the receiver was working
on anything, so with three senders taking turns at one receiver every earlier
sender's arrow stayed lit while the receiver worked on the next one.
"""

import itertools
import time
from collections import deque
from threading import Lock

MAX_EVENTS = 200
WINDOW_SECS = 30 * 60

# Why a send ended.
RECEIVER_IDLE = "receiver_idle"
STAGE = "stage"
END_LINE = "end_line"
SUPERSEDED = "superseded"

_events: deque[dict] = deque(maxlen=MAX_EVENTS)
_lock = Lock()
_ids = itertools.count(1)


def record(sender: str, receiver: str, now: float | None = None) -> dict:
    at = time.time() if now is None else now
    with _lock:
        for e in _events:
            if e["to"] == receiver and e["ended_at"] is None:
                e["ended_at"], e["why"] = at, SUPERSEDED
        entry = {
            "id": f"s{next(_ids)}",
            "from": sender,
            "to": receiver,
            "at": at,
            "ended_at": None,
            "why": None,
        }
        _events.append(entry)
        return dict(entry)


def end_for_receiver(receiver: str, why: str, now: float | None = None) -> list[str]:
    """End every open send to ``receiver`` made before now; returns their ids."""
    at = time.time() if now is None else now
    ended = []
    with _lock:
        for e in _events:
            if e["to"] == receiver and e["ended_at"] is None and e["at"] <= at:
                e["ended_at"], e["why"] = at, why
                ended.append(e["id"])
    return ended


def end(send_id: str, why: str, now: float | None = None) -> bool:
    at = time.time() if now is None else now
    with _lock:
        for e in _events:
            if e["id"] == send_id and e["ended_at"] is None:
                e["ended_at"], e["why"] = at, why
                return True
    return False


def recent(window: float = WINDOW_SECS, now: float | None = None) -> list[dict]:
    cutoff = (time.time() if now is None else now) - window
    with _lock:
        return [dict(e) for e in _events if e["at"] >= cutoff]


def clear() -> None:
    with _lock:
        _events.clear()
