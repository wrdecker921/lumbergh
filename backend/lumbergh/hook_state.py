"""Session state reported by Claude Code's own hooks, when a session sends them.

Screen-watching (idle_monitor) guesses a session's state from how its pane changes,
and an idle pane that repaints itself can look busy. A session whose Claude Code is
configured with the lb-hook command hook tells us exactly instead: its prompt was
submitted, it ended its turn, it is waiting on a permission prompt. For those
sessions the hook state wins; every other session keeps the screen guess.

In memory only. A restarted server starts empty and falls back to the screen until
the next hook event arrives.
"""

import time

from lumbergh.idle_detector import SessionState

_WORKING_EVENTS = frozenset({"UserPromptSubmit", "PreToolUse", "PostToolUse"})
_ASKING_NOTIFICATIONS = frozenset(
    {"permission_prompt", "elicitation_dialog", "elicitation_url_dialog", "agent_needs_input"}
)
# Events that end what we know: a new or resumed Claude, or one that quit. Until the
# next event the screen guess applies again.
_RESET_EVENTS = frozenset({"SessionStart", "SessionEnd"})

_states: dict[str, tuple[SessionState, float]] = {}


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
        _states.pop(name, None)
        return "reset"
    state = interpret(event, notification_type)
    if state is None:
        return "ignored"
    _states[name] = (state, time.time())
    return f"set:{state.value}"


def mark_waiting(name: str) -> str:
    """The turn ended by asking the user for something (see last_reply.asks_billy):
    the same "needs you" a permission prompt gives, until the next prompt."""
    _states[name] = (SessionState.BLOCKED, time.time())
    return f"set:{SessionState.BLOCKED.value}"


def current(name: str) -> SessionState | None:
    entry = _states.get(name)
    return entry[0] if entry else None


def forget(name: str) -> None:
    _states.pop(name, None)


def reset() -> None:
    _states.clear()
