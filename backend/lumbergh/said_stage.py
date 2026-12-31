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


def say(
    name: str,
    stage: str,
    note: str | None = None,
    needs_you: str | None = None,
    attach: list[str] | None = None,
) -> dict:
    """``attach``: absolute paths of files that go with ``needs_you`` (a mock, a screenshot)."""
    if stage not in SAID_STAGES:
        raise ValueError(f"unknown stage {stage!r}; one of: {', '.join(sorted(SAID_STAGES))}")
    record = {
        "stage": stage,
        "note": (" ".join(note.split())[:NOTE_MAX] or None) if note else None,
        "needs_you": (" ".join(needs_you.split())[:NOTE_MAX] or None) if needs_you else None,
        "attach": list(attach or []) if needs_you else [],
        "at": time.time(),
    }
    if record["needs_you"] and _between_turns(name):
        # Said from outside, with no turn running: there is no Stop to come, so the next
        # prompt is the answer. Without this it took a second one to clear the question.
        record["turn_ended_at"] = record["at"]
    table = get_session_data_db(name).table(_TABLE)
    table.truncate()
    table.insert(record)
    return record


def refuse_queued(name: str, at: float) -> None:
    """The review that the `queued` said at ``at`` asked for will not come, nor for one said
    since on that place in line: it no longer counts as the stage. What else was said with
    it (a question) stays."""
    table = get_session_data_db(name).table(_TABLE)
    docs = table.all()
    if docs and docs[0].get("stage") == "queued" and float(docs[0].get("at") or 0) >= at:
        table.update({"refused": True})


def _between_turns(name: str) -> bool:
    """The hooks say its last turn ended and no prompt came since."""
    docs = get_session_data_db(name).table(_PROMPT_TABLE).all()
    ended = docs[0].get("ended_at") if docs else None
    return ended is not None and float(ended) > float(docs[0].get("at") or 0)


def note_hook(name: str, event: str, now: float | None = None, was_idle: bool = False) -> None:
    """Keep what answers a question even while no board is open: the Stop that ends the
    turn which said --needs-you (stamped on the said record), and every prompt. ``was_idle``: the session was idle when
    this came. A prompt then means the asking turn was over though no Stop said so (Esc)."""
    at = time.time() if now is None else now
    db = get_session_data_db(name)
    if event not in ("UserPromptSubmit", "Stop"):
        return
    prompts = db.table(_PROMPT_TABLE)
    if event == "UserPromptSubmit":
        prompts.truncate()
        prompts.insert({"at": at})
        if not was_idle:
            return
        at -= 0.001  # the turn was over before this prompt
    else:
        last = prompt_at(name)
        prompts.truncate()
        prompts.insert({"at": last, "ended_at": at})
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
