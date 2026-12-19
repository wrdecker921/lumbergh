"""
Shared pytest fixtures for Lumbergh backend tests.
"""

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest
from tinydb import TinyDB

# Before anything imports lumbergh: the whole suite gets a throwaway data folder and a
# private tmux server. CONFIG_DIR is fixed when lumbergh.constants is first imported,
# so this has to happen here, not in a fixture. Without it a test that stored a
# session wrote into the real sessions.json (fork3 on the live dashboard), and the
# tmux integration tests made lbtest-* sessions on the user's own tmux server, which
# the live backend then tracked. See test_suite_isolation.py.
_SUITE_DIR = Path(tempfile.mkdtemp(prefix="lumbergh-suite-"))
os.environ["LUMBERGH_DATA_DIR"] = str(_SUITE_DIR / "data")
(_SUITE_DIR / "tmux").mkdir()
os.environ["TMUX_TMPDIR"] = str(_SUITE_DIR / "tmux")
# The gripe tests are about the desktop; test_workstation.py covers the laptop and the default.
os.environ["LUMBERGH_WORKSTATION"] = "desktop"
for _var in ("TMUX", "TMUX_PANE"):  # set inside tmux, and it would win over TMUX_TMPDIR
    os.environ.pop(_var, None)


def pytest_sessionstart():
    """Keep the suite's private tmux server up when it has no sessions. By default tmux
    shuts down with its last session, and a test that starts one while the previous test's
    server is still going away fails with "server exited"."""
    if shutil.which("tmux"):
        subprocess.run(
            ["tmux", "start-server", ";", "set-option", "-s", "exit-empty", "off"],
            capture_output=True,
        )


def pytest_sessionfinish():
    """Stop the suite's private tmux server (by its own socket path) and drop the folder."""
    for sock in (_SUITE_DIR / "tmux").glob("tmux-*/*"):
        subprocess.run(["tmux", "-S", str(sock), "kill-server"], capture_output=True)
    shutil.rmtree(_SUITE_DIR, ignore_errors=True)


@pytest.fixture
def temp_dir():
    """Create a temporary directory for test files."""
    with tempfile.TemporaryDirectory() as tmpdir:
        yield Path(tmpdir)


@pytest.fixture
def mock_tinydb(temp_dir):
    """Create a TinyDB instance using a temp file."""
    db_path = temp_dir / "test_db.json"
    db = TinyDB(db_path)
    yield db
    db.close()


@pytest.fixture
def mock_git_repo(temp_dir):
    """
    Create a mock git repository with some files and commits.

    Returns the path to the repo.
    """
    repo_path = temp_dir / "test_repo"
    repo_path.mkdir()

    # Initialize git repo
    subprocess.run(["git", "init"], cwd=repo_path, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=repo_path,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test User"],
        cwd=repo_path,
        capture_output=True,
    )

    # Create initial file and commit
    (repo_path / "README.md").write_text("# Test Repo\n")
    subprocess.run(["git", "add", "."], cwd=repo_path, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Initial commit"],
        cwd=repo_path,
        capture_output=True,
    )

    return repo_path


@pytest.fixture
def mock_git_repo_with_changes(mock_git_repo):
    """
    A git repo with uncommitted changes (modified and untracked files).
    """
    # Modify existing file
    (mock_git_repo / "README.md").write_text("# Test Repo\n\nModified content.\n")

    # Add untracked file
    (mock_git_repo / "new_file.txt").write_text("This is a new file.\n")

    return mock_git_repo


@pytest.fixture(autouse=True)
def isolated_worktree_registry(tmp_path, monkeypatch):
    """No test may record into the developer's own worktree registry.

    A row written from a test points at a tmp dir pytest then deletes, and every
    later reconcile of that registry fails on a repo that is no longer there.
    """
    from lumbergh import worktrees

    db = TinyDB(tmp_path / "test_worktrees.json")
    monkeypatch.setattr(worktrees, "get_worktrees_db", lambda: db)
    yield db
    db.close()


@pytest.fixture(autouse=True)
def isolated_session_data(tmp_path, monkeypatch):
    """No test may write into the developer's own session data.

    An IdleMonitor built in a test starts with no state, so its first poll reads
    every live tmux session as ``unknown -> working`` and persists that. The
    dashboard reads the persisted row, and the monitor only rewrites it on a
    transition — so a quiet session shows green long after the suite has exited.
    """
    from lumbergh import db_utils

    session_data = tmp_path / "session_data"
    session_data.mkdir()
    monkeypatch.setattr(db_utils, "SESSIONS_DATA_DIR", session_data)
    return session_data
