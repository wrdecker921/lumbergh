"""Which machine this Lumbergh runs on: ``desktop`` or ``laptop``.

One line, ``LUMBERGH_WORKSTATION=desktop``, in ``CONFIG_DIR/workstation.env``, or an
environment variable of that name, which wins. Lumbergh reads it itself, once, so it works
however it was started; a change needs a restart. Anything else (no file, an empty or unknown
value) is ``laptop``, the cautious side: what is only meant for the desktop stays off.

Ask ``is_desktop()`` in the backend before serving something that belongs on the desktop
only; hiding it in the page is not enough.
"""

import os
from functools import lru_cache

from lumbergh.constants import CONFIG_DIR

VARIABLE = "LUMBERGH_WORKSTATION"


def _from_file(variable: str) -> str:
    """A variable's last value in the file: ``KEY=value`` lines, quotes and ``export``
    allowed, as a shell would take them. Windows line ends and a BOM do no harm."""
    try:
        text = (CONFIG_DIR / "workstation.env").read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return ""
    found = ""
    for line in text.splitlines():
        key, eq, value = line.strip().removeprefix("export ").partition("=")
        if eq and key.strip() == variable:
            found = value.split(" #")[0].strip().strip("\"'")
    return found


@lru_cache(maxsize=8)
def setting(variable: str) -> str:
    """A line of workstation.env, or the environment variable of that name, which wins."""
    return os.environ.get(variable, "").strip() or _from_file(variable)


def name() -> str:
    return "desktop" if setting(VARIABLE).lower() == "desktop" else "laptop"


def is_desktop() -> bool:
    return name() == "desktop"
