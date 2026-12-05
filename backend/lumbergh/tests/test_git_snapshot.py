"""Per-folder branch and uncommitted-change counts for the dashboard."""

import subprocess

import pytest

from lumbergh import git_snapshot as gs


def _git(*args, cwd):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    _git("init", "-q", "-b", "main", cwd=tmp_path)
    (tmp_path / "a.txt").write_text("one\ntwo\n")
    _git("add", ".", cwd=tmp_path)
    _git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "x", cwd=tmp_path)
    return tmp_path


@pytest.fixture(autouse=True)
def _fresh():
    gs.clear()
    yield
    gs.clear()


def test_a_clean_repo_reports_its_branch(repo):
    assert gs.snapshot(str(repo)) == {
        "branch": "main",
        "detached": None,
        "files": 0,
        "insertions": 0,
        "deletions": 0,
    }


def test_uncommitted_changes_are_counted(repo):
    (repo / "a.txt").write_text("one\nTWO\nthree\n")
    (repo / "new.txt").write_text("hello\n")
    snap = gs.snapshot(str(repo))
    assert snap["files"] == 2  # one modified, one untracked
    assert (snap["insertions"], snap["deletions"]) == (2, 1)


def test_detached_head_shows_the_short_commit(repo):
    _git("checkout", "-q", "--detach", cwd=repo)
    snap = gs.snapshot(str(repo))
    assert snap["branch"] is None
    assert snap["detached"]
    assert len(snap["detached"]) >= 7


def test_a_folder_that_is_not_a_repo_gives_none(tmp_path):
    assert gs.snapshot(str(tmp_path)) is None


async def test_refresh_fills_the_cache_and_waits_a_minute(repo, monkeypatch):
    calls = []
    real = gs.snapshot
    monkeypatch.setattr(gs, "snapshot", lambda w: calls.append(w) or real(w))

    assert gs.get(str(repo)) is None
    await gs.refresh_stale([str(repo)])
    assert gs.get(str(repo))["branch"] == "main"
    await gs.refresh_stale([str(repo)])
    assert calls == [str(repo)]  # not re-checked within REFRESH_SECONDS


def test_parse_shortstat():
    assert gs._parse_shortstat(" 3 files changed, 12 insertions(+), 3 deletions(-)") == (12, 3)
    assert gs._parse_shortstat(" 1 file changed, 1 deletion(-)") == (0, 1)
    assert gs._parse_shortstat("") == (0, 0)
