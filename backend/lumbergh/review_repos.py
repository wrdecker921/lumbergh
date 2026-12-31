"""How each repo wants its review loops run: ``CONFIG_DIR/review/repos.json``.

Keyed by the repo's main folder (a worktree uses its main checkout's entry), like
checks.json next to it. Every field is optional:

    {"/home/me/projects/app": {"loop": true, "reviewer": "claude", "rounds": 3,
                               "checks": true, "finish": "direct"}}

``loop``: `lb stage <session> queued` starts a review loop (lumbergh.review_auto).
``reviewer``: a name from review.reviewers(). ``rounds``: 1 to review_loop.MAX_ROUNDS.
``checks``: run the project's own checks before each review. ``finish``: "direct" or
"pr"; stored only, nothing acts on it yet.

The file is outside every repo, and there is no endpoint that writes it, so a session
can't change the bar it is held to. A missing or bad file, or a bad field, means the
defaults, and the log says so (once per problem, not once per read).
"""

from __future__ import annotations

import json
import logging
import subprocess
from pathlib import Path
from typing import Any

from lumbergh import review, review_loop
from lumbergh.constants import CONFIG_DIR

logger = logging.getLogger(__name__)

DEFAULTS: dict[str, Any] = {
    "loop": False,
    "reviewer": review.DEFAULT_REVIEWER,
    "rounds": 3,
    "checks": True,
    "finish": "direct",
}
FINISHES = ("direct", "pr")

_logged: list[str] = []  # the problems last logged


def config_file() -> Path:
    return CONFIG_DIR / "review" / "repos.json"


def _valid(field: str, value: Any) -> bool:
    if field in ("loop", "checks"):
        return isinstance(value, bool)
    if field == "rounds":
        whole = isinstance(value, int) and not isinstance(value, bool)
        return whole and 1 <= value <= review_loop.MAX_ROUNDS
    if field == "reviewer":
        return isinstance(value, str) and value in review.reviewers()
    return value in FINISHES


def _settings(repo: str, entry: Any, problems: list[str]) -> dict[str, Any]:
    out = dict(DEFAULTS)
    if not isinstance(entry, dict):
        problems.append(f"{repo}: not an object; using the defaults")
        return out
    for field, value in entry.items():
        if field not in DEFAULTS:
            problems.append(f"{repo}: unknown field {field!r} ignored")
        elif _valid(field, value):
            out[field] = value
        else:
            problems.append(f"{repo}: bad {field} {value!r}; using {DEFAULTS[field]!r}")
    return out


def load() -> tuple[dict[str, dict[str, Any]], list[str], bool]:
    """(settings per repo folder, what was wrong, whether the file could be used). A
    missing file is usable (no repo has settings); an unreadable or broken one is not."""
    problems: list[str] = []
    repos: dict[str, dict[str, Any]] = {}
    usable = True
    try:
        data = json.loads(config_file().read_text())
        if not isinstance(data, dict):
            raise ValueError("not a JSON object")
        for key, entry in data.items():
            try:  # /home may be a link to /var/home
                repo = str(Path(key).expanduser().resolve())
            except (RuntimeError, ValueError, OSError) as e:  # "~nobody/app"
                problems.append(f"{key}: not a folder ({e}); ignored")
                continue
            repos[repo] = _settings(key, entry, problems)
    except FileNotFoundError:
        problems.append("no repos.json; using the defaults")
    except (OSError, ValueError) as e:
        usable = False
        problems.append(f"repos.json can't be used ({e}); using the defaults")
    if problems != _logged:
        _logged[:] = problems
        for p in problems:
            logger.warning("review settings: %s", p)
    return repos, problems, usable


def _rev_parse(workdir: str, what: str) -> Path | None:
    try:
        out = review._git(workdir, "rev-parse", "--path-format=absolute", what).strip()
    except (review.ReviewError, OSError, subprocess.SubprocessError):
        return None
    return Path(out).resolve() if out else None


def toplevel(workdir: str) -> str:
    """The folder of the checkout or worktree ``workdir`` is in (itself, outside git)."""
    return str(_rev_parse(workdir, "--show-toplevel") or Path(workdir).resolve())


def repo_of(workdir: str) -> str:
    """The main checkout's folder of the repo ``workdir`` is in (itself, outside git)."""
    common = _rev_parse(workdir, "--git-common-dir")
    if common is None:
        return str(Path(workdir).resolve())
    return str(common.parent if common.name == ".git" else common)


def of(repo: str) -> tuple[dict[str, Any], bool]:
    """(the settings of a main checkout, whether the file could be used)."""
    repos, _problems, usable = load()
    return repos.get(repo, dict(DEFAULTS)), usable
