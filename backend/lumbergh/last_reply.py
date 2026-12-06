"""What a session last worked on: Claude's final reply of its last turn, as one short line.

lb-hook sends that reply on Claude Code's Stop hook (see hook_state). It is reduced here
to plain text, one line and a few hundred characters, and kept in the session's data DB
so it survives a server restart. Sessions without the hook never get one, and the
dashboard shows a dash for them.

The same hooks also stamp the session's last real activity (a prompt sent, a turn
finished), which the dashboard's "Last active" prefers over when it was last opened.
"""

import re
from datetime import UTC, datetime

from lumbergh.db_utils import get_session_data_db

MAX_CHARS = 300
_TABLE = "last_reply"
_ACTIVITY_TABLE = "activity"

_FENCE = re.compile(r"```.*?(```|$)", re.DOTALL)
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_LINE_MARK = re.compile(r"^\s*(#{1,6}\s+|>\s*|[-*+]\s+|\d+[.)]\s+)", re.MULTILINE)
_INLINE_MARK = re.compile(r"(\*\*|__|`|~~)")


def shorten(text: str) -> str:
    """Plain text on one line, cut at a word boundary to at most MAX_CHARS."""
    text = _FENCE.sub(" ", text)
    text = _LINK.sub(r"\1", text)
    text = _LINE_MARK.sub("", text)
    text = _INLINE_MARK.sub("", text)
    text = " ".join(text.split())
    if len(text) <= MAX_CHARS:
        return text
    cut = text[: MAX_CHARS - 1]
    space = cut.rfind(" ")
    if space > MAX_CHARS // 2:
        cut = cut[:space]
    return cut.rstrip(" ,;:-") + "…"


def record(name: str, text: str) -> str | None:
    """Store the shortened reply for `name`; returns it, or None when nothing is left."""
    short = shorten(text)
    if not short:
        return None
    table = get_session_data_db(name).table(_TABLE)
    table.truncate()
    table.insert({"text": short, "at": datetime.now(tz=UTC).isoformat()})
    return short


def get(name: str) -> tuple[str, str] | tuple[None, None]:
    """(text, ISO time) of the session's last reply, or (None, None)."""
    try:
        docs = get_session_data_db(name).table(_TABLE).all()
    except Exception:
        return None, None
    if not docs:
        return None, None
    return docs[0].get("text"), docs[0].get("at")


def touch_activity(name: str) -> None:
    """Stamp `name` as active now (a prompt was sent or a turn finished)."""
    table = get_session_data_db(name).table(_ACTIVITY_TABLE)
    table.truncate()
    table.insert({"at": datetime.now(tz=UTC).isoformat()})


def last_activity(name: str) -> str | None:
    """ISO time of the session's last hook-reported activity, or None."""
    try:
        docs = get_session_data_db(name).table(_ACTIVITY_TABLE).all()
    except Exception:
        return None
    return docs[0].get("at") if docs else None
