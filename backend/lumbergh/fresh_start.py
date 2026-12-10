"""Start fresh before a pull-request hand-back: ``/clear``, then ``/rename <PR url>``.

Billy does this by hand every time he takes a PR to a repo's session: a clean context for
the PR, and the PR's link as the session's title line, one click from the PR. Lumbergh does
it only when the "Start fresh" box next to Send is ticked, and stops at the first step that
does not land, so a half-done ritual never carries on blind.

Checked on Claude Code 2.1.341, typed through tmux the way ``send_text`` types (literal
text, then Enter):

- ``/clear`` starts a new conversation in the same process. Its SessionStart hook reports
  ``source: "clear"`` (lb-hook forwards it), which is how we know it landed. The session's
  name survives a ``/clear``, which is why the old PR's name stayed.
- ``/rename <name>`` takes the name on the same line, keeps a URL intact, and prints
  ``Session renamed to: <name>``, wrapped across lines in a narrow pane.
"""

from __future__ import annotations

import re
import subprocess
import threading
import time

from lumbergh.constants import TMUX_CMD
from lumbergh.tmux_pty import send_text

# The input box needs a beat to settle after a slash command (see babysit's refresh gap).
GAP_SECONDS = 1.2
# How long to wait for each step to show that it landed.
WAIT_SECONDS = 10.0
_POLL = 0.2

# Only a plain GitHub PR link is typed as a name: no spaces or newlines that could turn
# into a second command.
_PR_URL = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/pull/\d+")

_clears: dict[str, float] = {}
_lock = threading.Lock()


class FreshStartError(Exception):
    pass


def safe_url(url: str) -> bool:
    return bool(_PR_URL.fullmatch(url or ""))


def note_clear(name: str) -> None:
    """The session's SessionStart hook said ``source: clear``."""
    with _lock:
        _clears[name] = time.time()


def _cleared_since(name: str, since: float) -> bool:
    with _lock:
        return _clears.get(name, 0.0) >= since


def _pane(ref: str) -> str:
    r = subprocess.run(
        [TMUX_CMD, "capture-pane", "-p", "-t", ref],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=5,
        check=False,
    )
    return r.stdout if r.returncode == 0 else ""


def _renamed(ref: str, url: str) -> bool:
    # Whitespace out: Claude Code wraps the confirmation to the pane's width.
    flat = "".join(_pane(ref).split())
    return "Sessionrenamedto:" + url in flat


def _wait(ok) -> bool:
    deadline = time.monotonic() + WAIT_SECONDS
    while True:
        if ok():
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(_POLL)


def run(name: str, ref: str, url: str) -> None:
    """Type ``/clear`` then ``/rename <url>`` into session ``name`` (tmux target ``ref``),
    each confirmed before the next; raises FreshStartError at the first that does not land."""
    if not safe_url(url):
        raise FreshStartError(f"not a GitHub pull request link: {url!r}; nothing was sent")
    since = time.time()
    if not send_text(ref, "/clear"):
        raise FreshStartError(f"could not type /clear into {name}; nothing else was sent")
    if not _wait(lambda: _cleared_since(name, since)):
        raise FreshStartError(
            f"/clear did not report back from {name}; nothing else was sent. Look at the "
            "session, then send again (or untick Start fresh)."
        )
    time.sleep(GAP_SECONDS)
    if not send_text(ref, f"/rename {url}"):
        raise FreshStartError(f"could not type /rename into {name}; the review was not sent")
    if not _wait(lambda: _renamed(ref, url)):
        raise FreshStartError(
            f"/rename did not confirm in {name}; the session was cleared but the review "
            "was not sent. Send again without Start fresh."
        )
    time.sleep(GAP_SECONDS)


def reset() -> None:
    with _lock:
        _clears.clear()
