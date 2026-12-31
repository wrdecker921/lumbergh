"""What a session runs on: its agent provider, and its model where Lumbergh knows it (QUA-342).

The provider is the one Lumbergh launches the session with: the session's own
``agent_provider``, else the global ``defaultAgent`` (as ``_relaunch_command`` resolves it).
A session created on the default stores no provider, so the stored field alone left most
cards blank. A key Lumbergh no longer offers is passed through as-is, never relabelled.

The model is known only for Claude Code, and only from the transcript the SessionStart hook
recorded for this session (``session_identity``), never a cwd guess: the last assistant line
there names the model that answered, so a ``/model`` switch shows on the next reply. Every
other harness, and a Claude session with no recorded transcript, gets no model; the page then
shows the provider alone.

Only a session Lumbergh launched has a provider: every launch path (create, scratch, Bill and
his spawns, the review queue) writes an ``agent_provider`` key, even as None. A row without
that key is a tmux session Lumbergh only touched (opened, paused) and never started, so it
gets none rather than the default's name.

The reads are bounded and run off the event loop (``list_sessions`` calls ``models`` in a
thread): per Claude session, its identity file and one ``stat`` of the transcript, and a tail
read only when the transcript changed. The tail is TAIL bytes, then MAX_TAIL if that held no
reply (one huge tool result or pasted image); if neither does, the model last seen in that
transcript is kept, so a big line never blanks the label.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from lumbergh import session_identity
from lumbergh.providers import DEFAULT_PROVIDER

TAIL = 64 * 1024
MAX_TAIL = 1024 * 1024
# A model name is an id: anything else in that field is not shown.
MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@-]{0,79}")
_SYNTHETIC = "<synthetic>"  # Claude Code's own placeholder turns, not a model

_cache: dict[str, tuple[tuple[int, int], str | None]] = {}


def provider(meta: dict, default_agent: str | None) -> str | None:
    """The provider key a stored session runs on; None for one Lumbergh never launched."""
    if "agent_provider" not in meta:
        return None
    if meta.get("agent_provider"):
        return meta["agent_provider"]
    if meta.get("type") == "pr_review":  # the queue's guard runs on Claude only
        return DEFAULT_PROVIDER
    return default_agent or DEFAULT_PROVIDER


def models(agents: dict[str, str | None], store: Path | None = None) -> dict[str, str | None]:
    """``model`` for each session name -> provider key: the batch list_sessions runs in a thread."""
    return {name: model(name, agent, store=store) for name, agent in agents.items()}


def model(name: str, agent: str | None, store: Path | None = None) -> str | None:
    """The model a session's agent last answered with, or None where it is not known."""
    if agent != "claude-code":
        return None
    identity = session_identity.read(name, store=store)
    if not identity or not identity.transcript_path:
        return None
    return _model_from_transcript(Path(identity.transcript_path))


def _model_from_transcript(path: Path) -> str | None:
    try:
        st = path.stat()
    except OSError:
        return None
    stamp = (st.st_mtime_ns, st.st_size)
    cached = _cache.get(str(path))
    if cached and cached[0] == stamp:
        return cached[1]
    found = _read_tail(path, st.st_size, TAIL)
    if found is None and st.st_size > TAIL:
        found = _read_tail(path, st.st_size, MAX_TAIL)
    if found is None and cached:
        found = cached[1]  # no reply in reach this time: keep the one seen before
    _cache[str(path)] = (stamp, found)
    return found


def _read_tail(path: Path, size: int, tail: int) -> str | None:
    try:
        with path.open("rb") as f:
            f.seek(max(0, size - tail))
            lines = f.read(tail).decode("utf-8", "replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            continue  # includes the partial first line of the tail
        if not isinstance(entry, dict) or entry.get("type") != "assistant":
            continue
        message = entry.get("message")
        name = message.get("model") if isinstance(message, dict) else None
        if not isinstance(name, str) or name == _SYNTHETIC:
            continue
        return name if MODEL.fullmatch(name) else None
    return None
