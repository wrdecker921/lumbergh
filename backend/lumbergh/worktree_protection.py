"""Worktrees the scan & reap view (and `reap` itself) must never remove.

Automatic: the checkout this Lumbergh server runs from, and any other checkout of
the same repository that has a Lumbergh server or Vite dev server running inside it
(the dev worktree behind localhost:5173). Manual: paths the user marked protected,
kept in CONFIG_DIR/protected_worktrees.json.
"""

import json
from pathlib import Path

from lumbergh.constants import CONFIG_DIR

STORE = CONFIG_DIR / "protected_worktrees.json"
SERVER_CHECKOUT = Path(__file__).resolve().parents[2]
_RUNNING_MARKERS = ("vite", "lumbergh")


def _manual() -> set[str]:
    try:
        data = json.loads(STORE.read_text())
        return {str(p) for p in data} if isinstance(data, list) else set()
    except (OSError, ValueError):
        return set()


def set_manual(path: Path, protected: bool) -> None:
    paths = _manual()
    key = str(path.resolve())
    if protected:
        paths.add(key)
    else:
        paths.discard(key)
    STORE.parent.mkdir(parents=True, exist_ok=True)
    STORE.write_text(json.dumps(sorted(paths), indent=2))


def protection(path: Path, processes: list[dict], common_repo: Path | None) -> dict | None:
    """Why ``path`` is protected (``{"reason", "auto"}``), or None if it isn't.

    ``processes`` are those running under the worktree (from reap_readiness) and
    ``common_repo`` the main checkout it belongs to (worktrees.parent_repo_of)."""
    resolved = path.resolve()
    if resolved == SERVER_CHECKOUT:
        return {"reason": "the checkout this Lumbergh server runs from", "auto": True}
    same_repo = common_repo is not None and common_repo.resolve() == _server_repo()
    if same_repo and any(m in p.get("cmd", "") for p in processes for m in _RUNNING_MARKERS):
        return {"reason": "a Lumbergh dev server is running from it", "auto": True}
    if str(resolved) in _manual():
        return {"reason": "marked protected", "auto": False}
    return None


def _server_repo() -> Path:
    from lumbergh.worktrees import parent_repo_of

    try:
        return parent_repo_of(SERVER_CHECKOUT).resolve()
    except Exception:
        return SERVER_CHECKOUT
