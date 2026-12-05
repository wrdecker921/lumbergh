"""The scan finds worktrees of repos with no live session, read-only and bounded."""

import subprocess
from pathlib import Path

import pytest

from lumbergh import worktree_scan as ws


def _git(*args, cwd):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def _repo_with_worktree(base: Path, name: str) -> tuple[Path, Path]:
    repo = base / name
    repo.mkdir(parents=True)
    _git("init", "-q", "-b", "main", cwd=repo)
    _git(
        "-c",
        "user.email=t@t",
        "-c",
        "user.name=t",
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        "x",
        cwd=repo,
    )
    wt = base / f"{name}-wt" / "feature"
    _git("worktree", "add", "-q", "-b", "feature", str(wt), cwd=repo)
    return repo.resolve(), wt.resolve()


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    ws.clear_cache()
    monkeypatch.setattr(ws.worktrees, "all_entries", list)
    yield
    ws.clear_cache()


def test_finds_a_worktree_of_a_repo_with_no_session(tmp_path):
    repo, wt = _repo_with_worktree(tmp_path / "projects", "orphaned")

    result = ws.scan({}, {}, str(tmp_path))

    paths = {r["path"]: r for r in result["worktrees"]}
    assert str(wt) in paths
    assert paths[str(wt)]["state"] == "orphan"
    assert str(repo) not in paths  # the main checkout itself is never listed
    assert result["capped"] is False


def test_finds_repos_from_stored_inactive_sessions(tmp_path):
    repo, wt = _repo_with_worktree(tmp_path / "elsewhere", "app")

    result = ws.scan({"old": {"workdir": str(repo)}}, {}, None)

    assert [r["path"] for r in result["worktrees"]] == [str(wt)]


def test_the_directory_search_is_capped(tmp_path, monkeypatch):
    for i in range(5):
        (tmp_path / f"d{i}").mkdir()
    monkeypatch.setattr(ws, "MAX_DIRS", 3)

    assert ws.scan({}, {}, str(tmp_path))["capped"] is True


def test_scanning_changes_nothing(tmp_path, monkeypatch):
    _repo_with_worktree(tmp_path / "projects", "r")
    removed = []
    monkeypatch.setattr(ws.worktrees, "remove_entry", lambda p: removed.append(p))
    ws.scan({}, {}, str(tmp_path))
    assert removed == []
