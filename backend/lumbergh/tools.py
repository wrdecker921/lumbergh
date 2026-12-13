"""Finding the command-line tools Lumbergh shells out to by name (gh, npx).

Lumbergh usually runs in the background (an autostart supervisor), with a smaller PATH
than a terminal: version managers and installers such as conda, nvm or Homebrew add their
folders from ~/.bashrc, which a background process never reads. On the laptop gh lives in
~/miniconda3/bin, so every gh call failed as "not found" while gh worked in the terminal.

find(name) looks, once per process and then cached:
1. the backend's own PATH;
2. the user's interactive shell, asked the way a terminal would be (``bash -ic
   'command -v NAME'``, short timeout; banners and noise in the output are ignored);
3. the usual install folders (conda, ~/.local/bin, /usr/local/bin, Homebrew, snap, nvm).
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

SHELL_TIMEOUT = 5

_found: dict[str, str | None] = {}

# Install folders outside HOME, searched after the per-user ones. A module constant so the
# tests can empty it: on a machine with Homebrew (Bazzite) the real gh and npx live here.
SYSTEM_DIRS: tuple[Path, ...] = (
    Path("/usr/local/bin"),
    Path("/usr/bin"),
    Path("/home/linuxbrew/.linuxbrew/bin"),
    Path("/snap/bin"),
)


def _usual_places(name: str) -> list[Path]:
    home = Path(os.environ.get("HOME") or Path.home())
    dirs = [
        home / "miniconda3" / "bin",
        home / "anaconda3" / "bin",
        home / "miniforge3" / "bin",
        home / ".local" / "bin",
        *SYSTEM_DIRS,
    ]
    nvm = sorted((home / ".nvm" / "versions" / "node").glob("*/bin"), reverse=True)
    return [d / name for d in dirs + nvm]


def _from_shell(name: str) -> str | None:
    """Ask the user's interactive shell where ``name`` is (its .bashrc runs)."""
    try:
        r = subprocess.run(
            ["bash", "-ic", f"command -v {name}"],
            capture_output=True,
            text=True,
            timeout=SHELL_TIMEOUT,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    for line in reversed(r.stdout.splitlines()):
        line = line.strip()
        if line.startswith("/") and line.endswith("/" + name) and os.access(line, os.X_OK):
            return line
    return None


def find(name: str) -> str | None:
    """Absolute path of the ``name`` command, or None if it is nowhere to be found."""
    if name in _found:
        return _found[name]
    path = shutil.which(name) or _from_shell(name)
    if not path:
        path = next((str(p) for p in _usual_places(name) if os.access(p, os.X_OK)), None)
    _found[name] = path
    return path


def reset() -> None:
    """Forget what was found (tests)."""
    _found.clear()
