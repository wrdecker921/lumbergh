"""Session state reported by Claude Code's own hooks, when a session sends them.

Screen-watching (idle_monitor) guesses a session's state from how its pane changes,
and an idle pane that repaints itself can look busy. A session whose Claude Code is
configured with the lb-hook command hook tells us exactly instead: its prompt was
submitted, it ended its turn, it is waiting on a permission prompt. For those
sessions the hook state wins; every other session keeps the screen guess.

Kept in memory and, once the server has called load(), in a small JSON file, so a
restarted server keeps trusting the last thing each session reported instead of falling
back to the screen guess until that session's next event. (A viewer attaching or leaving
resizes a pane and the agent repaints; the screen guess reads that as work.)
"""

import json
import os
import threading
import time
from pathlib import Path

from lumbergh.idle_detector import SessionState

_WORKING_EVENTS = frozenset({"UserPromptSubmit", "PreToolUse", "PostToolUse"})
_ASKING_NOTIFICATIONS = frozenset(
    {"permission_prompt", "elicitation_dialog", "elicitation_url_dialog", "agent_needs_input"}
)
# Events that end what we know: a new or resumed Claude, or one that quit. Until the
# next event the screen guess applies again.
_RESET_EVENTS = frozenset({"SessionStart", "SessionEnd"})

_states: dict[str, tuple[SessionState, float]] = {}
# When each session's last Stop arrived. Not the time in _states: an idle_prompt
# notification sets that too, about a minute after the turn ended.
_turn_ended: dict[str, float] = {}
# Sessions whose "blocked" is a reply that asked the user something (mark_waiting), not a
# prompt on the screen: there, typing is the answer.
_asked: set[str] = set()
# Hook events arrive on the server's worker threads and the idle monitor forgets states
# from the event loop: every change and save of _states happens under this lock.
_lock = threading.RLock()
# A state read back at startup older than this is dropped (the screen guess applies until
# the session's next event). While the server was down a session may have been answered
# or have finished and its events were lost, so an old saved "needs you" would otherwise
# stand until the next prompt. Seconds; LUMBERGH_HOOK_RESTORE_MAX_AGE overrides.
RESTORE_MAX_AGE_DEFAULT = 3600


def restore_max_age() -> float:
    try:
        return float(os.environ.get("LUMBERGH_HOOK_RESTORE_MAX_AGE", RESTORE_MAX_AGE_DEFAULT))
    except ValueError:
        return RESTORE_MAX_AGE_DEFAULT


# Set by load(); until then (tests, scripts) nothing is written to disk.
_path: Path | None = None


def load(path: Path | None = None) -> None:
    """Read the saved states and keep saving to that file from now on."""
    global _path
    if path is None:
        from lumbergh.constants import CONFIG_DIR

        path = CONFIG_DIR / "hook_state.json"
    _path = path
    try:
        saved = json.loads(path.read_text())
        loaded = {name: (SessionState(e[0]), float(e[1])) for name, e in saved.items()}
        asked = {name for name, e in saved.items() if len(e) > 2 and e[2] == "asked"}
        oldest = time.time() - restore_max_age()
        loaded = {name: entry for name, entry in loaded.items() if entry[1] >= oldest}
    except (OSError, ValueError, TypeError, AttributeError, LookupError):
        # Unreadable or not {name: [state, time]}: start empty rather than not start.
        return
    with _lock:
        _states.update(loaded)
        _asked.update(asked & loaded.keys())


def _save() -> None:
    """Write the states; call with _lock held."""
    if _path is None:
        return
    try:
        tmp = _path.with_suffix(".tmp")
        rows = {
            n: [s.value, at, *(["asked"] if n in _asked else [])] for n, (s, at) in _states.items()
        }
        tmp.write_text(json.dumps(rows))
        tmp.replace(_path)
    except OSError:
        pass


def _set(name: str, state: SessionState | None, asked: bool = False) -> None:
    with _lock:
        before = (_states[name][0], name in _asked) if name in _states else (None, False)
        (_asked.add if asked else _asked.discard)(name)
        if state is None:
            _states.pop(name, None)
            _turn_ended.pop(name, None)
        else:
            _states[name] = (state, time.time())
        # Write only when what a session reports changes, not on every tool call.
        if before != (state, asked):
            _save()


def interpret(event: str, notification_type: str | None = None) -> SessionState | None:
    """The state a hook event implies, or None when it says nothing about state."""
    if event in _WORKING_EVENTS:
        return SessionState.WORKING
    if event == "PermissionRequest":
        return SessionState.BLOCKED
    if event == "Stop":
        return SessionState.IDLE
    if event == "Notification":
        if notification_type in _ASKING_NOTIFICATIONS:
            return SessionState.BLOCKED
        if notification_type == "idle_prompt":
            return SessionState.IDLE
    return None


def record(name: str, event: str, notification_type: str | None = None) -> str:
    """Apply one hook event; returns what happened ("set:<state>", "reset", "ignored")."""
    if event in _RESET_EVENTS:
        _set(name, None)
        return "reset"
    state = interpret(event, notification_type)
    if state is None:
        return "ignored"
    _set(name, state)
    if event == "Stop":
        with _lock:
            _turn_ended[name] = time.time()
    return f"set:{state.value}"


def mark_waiting(name: str) -> str:
    """The turn ended by asking the user for something (see last_reply.asks_billy):
    the same "needs you" a permission prompt gives, until the next prompt."""
    _set(name, SessionState.BLOCKED, asked=True)
    return f"set:{SessionState.BLOCKED.value}"


def asked_in_reply(name: str) -> bool:
    """It is blocked by a reply that asked the user something, not by a prompt on its screen."""
    return name in _asked


def current(name: str) -> SessionState | None:
    entry = _states.get(name)
    return entry[0] if entry else None


def turn_ended_at(name: str) -> float | None:
    """When the session last reported the end of a turn (Stop), if it has."""
    return _turn_ended.get(name)


def forget(name: str) -> None:
    _set(name, None)


def reset() -> None:
    """Forget everything and stop saving (tests)."""
    global _path
    with _lock:
        _states.clear()
        _turn_ended.clear()
    _path = None
