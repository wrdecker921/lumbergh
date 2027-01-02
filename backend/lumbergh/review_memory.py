"""The loop reviewer's memory: one conversation per change, resumed round after round.

Round 1 of a loop on a change starts a Claude conversation with an id of ours; each later
round, of that loop or the next, resumes it, with the same locked command otherwise
(review.claude_command): checked on a resumed run, the tools and the read limits hold. The id
is kept with the change (review_change) and dropped when the change lands or is stopped. Only
loops use this. The reviewer that gates a ship (ship_review), a single review, and the
reviewer's reply to a contested finding never do: they start fresh.

Claude Code keeps a conversation as a file in its project folder for the worktree, next to
the session's own, where `claude --continue` would take the newest for the session's. So it
is there only while a review runs, and in CONFIG_DIR/reviews/memory between them.

While it is there no session may be started in that folder with ``--continue``, and a review
does not begin while one is starting (``may_launch``).

A review that fails, or a conversation that can't be found, costs the memory and nothing
else: the next round starts fresh and is told the earlier findings, as every round is.
"""

from __future__ import annotations

import contextlib
import logging
import shutil
import threading
import time
import uuid
from typing import TYPE_CHECKING

from lumbergh import review, review_change, review_events
from lumbergh.constants import CONFIG_DIR

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

logger = logging.getLogger(__name__)

# How long a session may take from being allowed to start until Claude has picked its
# conversation: restart-agent first waits for the old one to exit.
LAUNCH_SECONDS = 45.0

_turns = threading.Lock()
_reviewing: set[str] = set()  # worktrees whose reviewer's conversation is out now
_launching: dict[str, float] = {}  # worktrees a session is starting in, and until when


def may_launch(workdir: str) -> bool:
    """Whether a session may now start with the folder's last conversation. If so, a review
    there waits until it has."""
    root = review.review_root(workdir)
    with _turns:
        if root in _reviewing:
            return False
        _launching[root] = time.monotonic() + LAUNCH_SECONDS
        return True


def _take_turn(root: str) -> None:
    while True:
        with _turns:
            left = _launching.get(root, 0.0) - time.monotonic()
            if left <= 0:
                _launching.pop(root, None)
                _reviewing.add(root)
                return
        time.sleep(min(left, 1.0))


Result = tuple[str, float | None, list[str]]


def _kept(talk_id: str) -> Path:
    return CONFIG_DIR / "reviews" / "memory" / f"{uuid.UUID(talk_id)}.jsonl"


def _in_claude(talk_id: str) -> Path | None:
    """Its file in Claude Code's own folder, while a review runs (or was cut off)."""
    return next((review._claude_home() / "projects").glob(f"*/{uuid.UUID(talk_id)}.jsonl"), None)


def _clear(talk_id: str) -> None:
    """Remove what Claude Code keeps of it: files and folders with exactly its id as name."""
    name = str(uuid.UUID(talk_id))
    home = review._claude_home()
    for path in [*home.glob(f"projects/*/{name}.jsonl"), *home.glob(f"projects/*/{name}"),
                 *home.glob(f"*/{name}")]:  # fmt: skip
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink(missing_ok=True)


def drop(change: review_change.Change) -> None:
    """Forget the conversation; the caller saves the change."""
    if change.reviewer:
        _clear(change.reviewer["id"])
        _kept(change.reviewer["id"]).unlink(missing_ok=True)
        change.reviewer = None


def forget(workdir: str) -> None:
    with review_change.edit(workdir) as change:
        drop(change)


def sweep() -> None:
    """At server start, before any review: a conversation still in Claude Code's folder is
    of a review the restart cut off."""
    for change in review_change.every():
        if change.reviewer and _in_claude(change.reviewer["id"]):
            drop(change)
            review_change.save(change)


def _begin(workdir: str, reviewer: str) -> review.Talk:
    """The change's conversation, back where Claude Code finds it, or a new one."""
    root = review.review_root(workdir)
    with review_change.edit(workdir) as change:
        had = change.reviewer
        if had and had["reviewer"] == reviewer and had["cwd"] == root and had.get("folder"):
            kept = _kept(had["id"])
            there = review._claude_home() / "projects" / had["folder"]
            if kept.is_file():
                there.mkdir(parents=True, exist_ok=True)
                shutil.move(kept, there / kept.name)
                return review.Talk(had["id"], resume=True, spent=had["spent"])
        drop(change)
        talk = review.Talk(str(uuid.uuid4()))
        change.reviewer = {"id": talk.id, "reviewer": reviewer, "cwd": root, "spent": 0.0}
        return talk


def _keep(workdir: str, talk: review.Talk) -> None:
    """Put the conversation away until the next round."""
    with review_change.edit(workdir) as change:
        live = _in_claude(talk.id)
        if live and change.reviewer and change.reviewer["id"] == talk.id:
            kept = _kept(talk.id)
            kept.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            change.reviewer |= {"folder": live.parent.name, "spent": talk.spent}
            shutil.move(live, kept)
        elif change.reviewer and change.reviewer["id"] == talk.id:
            drop(change)
        _clear(talk.id)


class Remembered:
    """Runs a loop's review in its change's conversation."""

    def __init__(
        self,
        workdir: str,
        reviewer: str,
        model: str | None = None,
        events: review_events.Run | None = None,
    ):
        self._workdir = workdir
        self._events = events
        self._reviewer = reviewer
        # Another model starts a conversation of its own.
        self._who = f"{reviewer} on {model}" if model else reviewer

    def run(self, once: Callable[[review.Talk | None], Result]) -> Result:
        passes = review.reviewers()[self._reviewer]["passes"]
        if len(passes) != 1 or passes[0].get("kind") != "claude_cli":
            with self._told(resumed=False):
                return once(None)  # several passes have no one conversation
        root = review.review_root(self._workdir)
        _take_turn(root)
        try:
            return self._resumed_or_new(once)
        finally:
            with _turns:
                _reviewing.discard(root)

    def _told(self, resumed: bool) -> contextlib.AbstractContextManager[None]:
        return self._events.going(resumed) if self._events else contextlib.nullcontext()

    def _resumed_or_new(self, once: Callable[[review.Talk | None], Result]) -> Result:
        talk = _begin(self._workdir, self._who)
        try:
            return self._run(once, talk)
        except review.NoTalkError:
            if not talk.resume:
                raise
            logger.info("the reviewer's conversation on %s is gone; starting fresh", self._workdir)
            return self._run(once, _begin(self._workdir, self._who))

    def _run(self, once: Callable[[review.Talk | None], Result], talk: review.Talk) -> Result:
        review.live_talks[talk.id] = review.review_root(self._workdir)
        try:
            with self._told(talk.resume):
                result = once(talk)
        except BaseException:
            _clear(talk.id)
            try:
                forget(self._workdir)
            except Exception:  # never instead of the review's own error, which says its cost
                logger.warning("could not forget the reviewer's conversation", exc_info=True)
            raise
        else:
            try:
                _keep(self._workdir, talk)
            except Exception:  # the review is done and paid for; only the memory is lost
                logger.warning("could not keep the reviewer's conversation", exc_info=True)
                _clear(talk.id)
            return result
        finally:
            review.live_talks.pop(talk.id, None)
