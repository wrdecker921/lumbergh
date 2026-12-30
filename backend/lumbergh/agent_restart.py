"""Restart just the agent in a session's agent window, keeping its conversation.

The light sibling of Reset: Reset kills every window in the session and starts
over; this asks the agent to quit (``/exit``), waits for the shell prompt to come
back, then runs the session's launch command (``claude --continue || claude``) in
the same window. Other windows, and whatever runs in them, are untouched.

Used to pick up an installed Claude Code update ("restart to apply"). Refuses
rather than guessing: no agent running, an agent that is remote control rather
than a chat (``claude remote`` / ``claude remote-control`` -- relaunching with
``--continue`` would not bring that back), or an agent that won't exit in time.
"""

import asyncio
import os
import shutil
from collections.abc import Awaitable, Callable
from pathlib import Path

from lumbergh.targets import AGENT_COMMANDS
from lumbergh.tmux_pty import _pane_pids, _read_process_tree, send_text

EXIT_TIMEOUT_SECONDS = 15.0
POLL_SECONDS = 0.25
# A moment for the shell to print its prompt after the agent exits.
PROMPT_SETTLE_SECONDS = 0.5
# Arguments that mark an agent process as remote control rather than a chat.
REMOTE_ARGS = frozenset({"remote", "remote-control", "--remote-control"})


class RestartRefusedError(Exception):
    """The restart was not attempted, or stopped before relaunching."""


def _read_argv(pid: int) -> list[str]:
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            return [a.decode(errors="replace") for a in f.read().split(b"\0") if a]
    except OSError:
        return []


def _agent_pids(ref: str) -> list[int]:
    children, comm = _read_process_tree()
    found: list[int] = []
    seen: set[int] = set()
    stack = list(_pane_pids(ref))
    while stack:
        pid = stack.pop()
        if pid in seen:
            continue
        seen.add(pid)
        if comm.get(pid) in AGENT_COMMANDS:
            found.append(pid)
        stack.extend(children.get(pid, []))
    return found


def _launchers() -> list[Path]:
    """Where the ``claude`` command lives: the native installer's link, and whatever
    ``claude`` this process finds on its PATH."""
    found = [Path.home() / ".local" / "bin" / "claude"]
    on_path = shutil.which("claude")
    if on_path:
        found.append(Path(on_path))
    return found


def _newer_installed(exe: str) -> bool:
    """A native install (one file per version, in a ``versions`` folder) whose
    ``claude`` command now resolves to a different file in that same folder. Quiet
    (False) on any other layout, or when no launcher points into that folder."""
    running = Path(exe)
    if running.parent.name != "versions":
        return False
    for launcher in _launchers():
        try:
            current = launcher.resolve(strict=True)
        except OSError:
            continue
        if current.parent == running.parent and current != running:
            return True
    return False


def agent_binary_replaced(ref: str) -> bool:
    """Whether the agent in ``ref`` runs an older program than the one installed now --
    an update it will only pick up after a restart. Two layouts: npm replaces the file
    (the running one shows as deleted); the native installer keeps every version and
    moves the ``claude`` link to the new one. More dependable than the footer notice,
    which each Claude only shows once it has noticed the update itself."""
    for pid in _agent_pids(ref):
        try:
            exe = os.readlink(f"/proc/{pid}/exe")
        except OSError:
            continue
        if exe.endswith(" (deleted)") or _newer_installed(exe):
            return True
    return False


def agent_argvs(ref: str) -> list[list[str]]:
    """Command lines of the agent processes running in the window ``ref``."""
    return [_read_argv(pid) for pid in _agent_pids(ref)]


def is_remote_control(argvs: list[list[str]]) -> bool:
    return any(REMOTE_ARGS & set(argv[1:]) for argv in argvs)


def restart_blocker(ref: str) -> str | None:
    """Why this window's agent can't be light-restarted, or None if it can."""
    argvs = agent_argvs(ref)
    if not argvs:
        return "no agent is running in this session"
    if is_remote_control(argvs):
        return "this session runs remote control, not a chat; restart it by hand"
    return None


async def restart_agent(
    ref: str,
    launch_command: str,
    *,
    timeout: float = EXIT_TIMEOUT_SECONDS,
    sleep: Callable[[float], Awaitable[object]] = asyncio.sleep,
) -> None:
    """Ask the agent in ``ref`` to exit, wait for it, then relaunch it there."""
    blocker = restart_blocker(ref)
    if blocker:
        raise RestartRefusedError(blocker)
    if not send_text(ref, "/exit"):
        raise RestartRefusedError("could not send /exit to the session")
    waited = 0.0
    while agent_argvs(ref):
        if waited >= timeout:
            # Never type the launch command into a window whose agent is still up:
            # it would arrive as a chat message, not a shell command.
            raise RestartRefusedError(
                f"the agent did not exit within {timeout:.0f}s; nothing relaunched"
            )
        await sleep(POLL_SECONDS)
        waited += POLL_SECONDS
    await sleep(PROMPT_SETTLE_SECONDS)
    if not send_text(ref, launch_command):
        raise RestartRefusedError("the agent exited but the relaunch could not be typed")
