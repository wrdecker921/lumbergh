"""How each repo wants its review loops run: ``CONFIG_DIR/review/repos.json``.

Keyed by the repo's main folder (a worktree uses its main checkout's entry), like
checks.json next to it. Every field is optional:

    {"/home/me/projects/app": {"loop": true, "reviewer": "claude", "rounds": 3,
                               "checks": true, "finish": "direct"}}

The fields, besides the ones above ``model``, ``final_reviewer`` and ``final_model``:

``loop``: `lb stage <session> queued` starts a review loop (lumbergh.review_auto).
``reviewer``: the loop's reviewer, a name from review.reviewers(); ``model``: the model it
runs on (review.CLAUDE_MODELS), null for the reviewer's own. ``final_reviewer`` and
``final_model``: who gives the last word before a ship (lumbergh.ship_review); only
Lumbergh's own ships have one, so for other repos they are stored only. ``rounds``: 1 to review_loop.MAX_ROUNDS.
``checks``: run the project's own checks before each review. ``finish``: "direct" or
"pr"; stored only, nothing acts on it yet.

The file is outside every repo. Billy changes it from a session's create and edit dialogs
(``save``, behind PUT /api/review/repos): Lumbergh's page, from this machine or over
Tailscale. No `lb` command does, and the agent token does not open it, so a session at work
has no way offered to change the bar it is held to. A missing or bad file, or a bad field, means the
defaults, and the log says so (once per problem, not once per read).
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any

from lumbergh import review, review_loop
from lumbergh.constants import CONFIG_DIR

logger = logging.getLogger(__name__)

DEFAULTS: dict[str, Any] = {
    "loop": False,
    "reviewer": review.DEFAULT_REVIEWER,
    "model": None,
    "final_reviewer": "claude",
    "final_model": "opus",
    "rounds": 3,
    "checks": True,
    "finish": "direct",
}
FINISHES = ("direct", "pr")
# Shown in the dialogs, not to be picked: what keeps a Claude reviewer inside its folder
# (review.claude_command) has no like for these yet.
BLOCKED = {"gemini": {"label": "Gemini", "blocked": "needs a sealed space first"}}

_logged: list[str] = []  # the problems last logged
_guard = threading.Lock()


class SettingsError(Exception):
    """Why settings were not saved, in words for the page. ``status``: the HTTP one."""

    def __init__(self, status: int, why: str):
        super().__init__(why)
        self.status = status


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
    if field == "model":
        return value is None or value in review.CLAUDE_MODELS
    if field == "final_reviewer":
        return value == "claude"
    if field == "final_model":
        return value in review.CLAUDE_MODELS
    return value in FINISHES


def brands() -> dict[str, list[dict[str, Any]]]:
    """What the dialogs offer for each reviewer: its models, or why it can't be picked."""
    models = list(review.CLAUDE_MODELS)
    loop = []
    for name, spec in review.reviewers().items():
        label = "Claude" if name == review.DEFAULT_REVIEWER else spec.get("label", name)
        own = {p.get("model", "sonnet") for p in spec.get("passes", [])}
        loop.append(
            {
                "name": name,
                "label": label,
                "models": models,
                "default_model": own.pop() if len(own) == 1 else None,
            }
        )
    blocked = [{"name": name, **b, "models": []} for name, b in BLOCKED.items()]
    final = [
        {
            "name": "claude",
            "label": "Claude",
            "models": models,
            "default_model": DEFAULTS["final_model"],
        }
    ]
    return {
        "reviewer": loop + [b for b in blocked if b["name"] not in review.reviewers()],
        "final_reviewer": final + blocked,
    }


def save(repo: str, changes: dict[str, Any]) -> dict[str, Any]:
    """Change some of one repo's settings and return them all. Every other entry, and any
    field of this one it does not know, stays as it is."""
    for field, value in changes.items():
        if field not in DEFAULTS:
            raise SettingsError(400, f"unknown setting {field!r}")
        if not _valid(field, value):
            raise SettingsError(400, f"bad {field}: {value!r}")
    path = config_file().resolve()  # written through, when it is a link
    with _guard:
        try:
            data = json.loads(path.read_text())
        except FileNotFoundError:
            data = {}
        except (OSError, ValueError) as e:
            raise SettingsError(409, f"{path} can't be read, fix it first: {e}") from e
        if not isinstance(data, dict):
            raise SettingsError(409, f"{path} is not a JSON object, fix it first")
        key = next((k for k in reversed(data) if _resolved(k) == repo), repo)
        entry = data.get(key, {})
        if not isinstance(entry, dict):
            raise SettingsError(409, f"{path}: the entry of {key} is not an object, fix it first")
        data[key] = entry | changes
        _write(path, json.dumps(data, indent=2) + "\n")
    return of(repo)[0]


def _resolved(key: str) -> str | None:
    try:  # /home may be a link to /var/home
        return str(Path(key).expanduser().resolve())
    except (RuntimeError, ValueError, OSError):  # "~nobody/app"
        return None


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".repos-")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        if path.exists():
            os.chmod(tmp, path.stat().st_mode & 0o777)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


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
    return checkout_of(common) if common else str(Path(workdir).resolve())


def checkout_of(common: Path) -> str:
    """The main checkout's folder, given the repo's common git folder."""
    return str(common.parent if common.name == ".git" else common)


def of(repo: str) -> tuple[dict[str, Any], bool]:
    """(the settings of a main checkout, whether the file could be used)."""
    repos, _problems, usable = load()
    return repos.get(repo, dict(DEFAULTS)), usable
