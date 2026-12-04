"""Open a session's folder (and optionally a file) in a desktop editor.

The command is fixed server-side -- `zed` by default, `LUMBERGH_EDITOR_CMD` to
override -- and never comes from a request. It runs as an argument list (no
shell), detached, on the machine running Lumbergh: pressing the button from a
phone opens the editor on that machine's desktop.
"""

import getpass
import os
import shutil
import subprocess
from pathlib import Path

DEFAULT_EDITOR = "zed"


def editor_command() -> str:
    return os.environ.get("LUMBERGH_EDITOR_CMD", "").strip() or DEFAULT_EDITOR


def resolve_editor() -> str | None:
    """The editor's full path, or None when it isn't installed here.

    ~/.local/bin is checked explicitly: the server is often started from a boot
    script whose PATH doesn't include it, which is where per-user launchers (like
    the WSL `zed` wrapper) live.
    """
    cmd = editor_command()
    found = shutil.which(cmd)
    if found:
        return found
    local = Path.home() / ".local" / "bin" / cmd
    if local.is_file() and os.access(local, os.X_OK):
        return str(local)
    return None


def launch(editor: str, paths: list[Path]) -> None:
    """Start the editor detached, so neither its runtime nor its exit touches us."""
    # WSL launchers (Zed's, VS Code's) build "user@distro" from $USER; a server
    # started by a boot task may not have it, so fill it in.
    env = {**os.environ}
    env.setdefault("USER", getpass.getuser())
    # Fixed executable, argument list, no shell.
    subprocess.Popen(
        [editor, *[str(p) for p in paths]],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        close_fds=True,
        env=env,
    )
