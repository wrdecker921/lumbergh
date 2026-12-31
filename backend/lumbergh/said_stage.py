"""A stage a session or script said outright (`lb stage`), stored with the session.

Kept in the session's data DB, like last_reply, so it survives a restart. One record per
session: the newest said stage replaces the last. work_state decides how long it wins.
"""

import time

from lumbergh.db_utils import get_session_data_db
from lumbergh.work_state import SAID_STAGES

_TABLE = "said_stage"
_PROMPT_TABLE = "prompt"
NOTE_MAX = 300


def say(name: str, stage: str, note: str | None = None, needs_you: str | None = None) -> dict:
    if stage not in SAID_STAGES:
        raise ValueError(f"unknown stage {stage!r}; one of: {', '.join(sorted(SAID_STAGES))}")
    record = {
        "stage": stage,
        "note": (" ".join(note.split())[:NOTE_MAX] or None) if note else None,
        "needs_you": (" ".join(needs_you.split())[:NOTE_MAX] or None) if needs_you else None,
        "at": time.time(),
    }
    table = get_session_data_db(name).table(_TABLE)
    table.truncate()
    table.insert(record)
    return record


def note_hook(name: str, event: str, now: float | None = None) -> None:
    """Keep what answers a question even while no board is open: the Stop that ends the
    turn which said --needs-you (stamped on the said record), and every prompt."""
    at = time.time() if now is None else now
    db = get_session_data_db(name)
    if event == "UserPromptSubmit":
        prompts = db.table(_PROMPT_TABLE)
        prompts.truncate()
        prompts.insert({"at": at})
        return
    if event != "Stop":
        return
    said = db.table(_TABLE)
    docs = said.all()
    open_question = docs and docs[0].get("needs_you") and not docs[0].get("turn_ended_at")
    if open_question and at > float(docs[0].get("at") or 0):
        said.update({"turn_ended_at": at})


def prompt_at(name: str) -> float | None:
    """When the session last had a prompt submitted (hook-reported), if ever."""
    try:
        docs = get_session_data_db(name).table(_PROMPT_TABLE).all()
    except Exception:
        return None
    return float(docs[0]["at"]) if docs and docs[0].get("at") else None


def get(name: str) -> dict | None:
    try:
        docs = get_session_data_db(name).table(_TABLE).all()
    except Exception:
        return None
    return dict(docs[0]) if docs else None
