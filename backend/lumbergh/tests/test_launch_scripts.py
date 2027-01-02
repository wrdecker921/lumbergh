"""The scripts that type ``claude --continue`` themselves ask the shared check first."""

import shutil
import subprocess
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from lumbergh import launch_check, review, review_change, review_memory
from lumbergh.agent_cli import main as lb
from lumbergh.routers import review as review_router

REPO = Path(__file__).resolve().parents[3]
TALK = "11111111-2222-3333-4444-555555555555"


@pytest.fixture
def folder(tmp_path, monkeypatch):
    path = tmp_path / "app"
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    monkeypatch.setattr(review_change, "CONFIG_DIR", tmp_path / "cfg")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    yield path
    review_memory._reviewing.clear()
    review_memory._launching.clear()


@pytest.fixture
def server(monkeypatch):
    """Lumbergh's own endpoint, reached as `lb` reaches it."""
    app = FastAPI()
    app.include_router(review_router.router)
    client = TestClient(app)
    monkeypatch.setattr(lb, "_request", lambda m, path, **kw: client.request(m, path, **kw))


def no_server(monkeypatch, status=None):
    def request(*_a, **_kw):
        if status is None:
            raise httpx.ConnectError("refused")
        return httpx.Response(status, json={})

    monkeypatch.setattr(lb, "_request", request)


def leave_a_talk(tmp_path, folder):
    """What a server that was cut off in the middle of a loop's review leaves behind."""
    change = review_change.of(str(folder))
    root = review.review_root(str(folder))
    change.reviewer = {"id": TALK, "reviewer": "claude", "cwd": root, "spent": 0.0}
    review_change.save(change)
    path = tmp_path / "claude" / "projects" / "-app" / f"{TALK}.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text("turn\n")
    return path


@pytest.mark.usefixtures("server")
def test_the_server_refuses_while_the_reviewer_is_there(folder, capsys):
    review_memory._reviewing.add(review.review_root(str(folder)))
    assert lb.main(["launch-check", str(folder)]) == 1
    assert "reviewer is at work" in capsys.readouterr().out


@pytest.mark.usefixtures("server")
def test_otherwise_it_may_start_and_a_review_waits_for_it(folder):
    assert lb.main(["launch-check", str(folder)]) == 0
    assert review.review_root(str(folder)) in review_memory._launching


@pytest.mark.parametrize("status", [None, 401, 404, 500])
def test_with_no_answer_from_a_server_the_disk_says(folder, tmp_path, monkeypatch, status):
    no_server(monkeypatch, status)
    assert launch_check.may_continue(str(folder)) == (True, "")
    left = leave_a_talk(tmp_path, folder)
    assert launch_check.may_continue(str(folder)) == (False, launch_check.WHY)
    assert launch_check.may_continue(str(tmp_path)) == (True, "")  # another folder
    left.unlink()
    assert launch_check.may_continue(str(folder)) == (True, "")


def bin_dir(tmp_path, **scripts):
    """Fake commands; each writes its name and arguments to ``ran``."""
    d = tmp_path / "bin"
    d.mkdir()
    for name, body in scripts.items():
        script = d / name
        script.write_text(f'#!/bin/bash\necho "{name} $*" >> "{tmp_path}/ran"\n{body}\n')
        script.chmod(0o755)
    return f"{d}:/usr/bin:/bin"


NO_SESSION = '[ "$1" = has-session ] && exit 1\nexit 0'


@pytest.mark.parametrize("may", [True, False])
def test_lb_spin(tmp_path, folder, may):
    answer = "exit 0" if may else "echo the reviewer is at work; exit 1"
    path = bin_dir(tmp_path, tmux=NO_SESSION, lb=answer)
    (tmp_path / "registry").write_text(f"app {folder}\n")
    copy = tmp_path / "lb-spin"  # it is installed as a copy, far from the repo
    shutil.copy(REPO / "local" / "lb-spin", copy)
    out = subprocess.run(
        ["bash", str(copy), "app"],
        env={"PATH": path, "HOME": str(tmp_path), "LB_SPIN_REGISTRY": str(tmp_path / "registry")},
        capture_output=True,
        text=True,
    )
    ran = (tmp_path / "ran").read_text()
    assert f"lb launch-check {folder}" in ran
    assert ("claude --continue" in ran, "new-session" in ran) == (may, may)
    assert out.returncode == (0 if may else 1)
    assert ("not started: the reviewer is at work" in out.stderr) is not may


@pytest.mark.parametrize(
    ("lb_is", "said"),
    [
        (None, "command not found"),
        ("echo Traceback >&2; echo 'ModuleNotFoundError: no httpx' >&2; exit 1", "no httpx"),
        ("echo 'error: unknown command'; exit 2", "unknown command"),
        ("exit 3", "(exit 3): it said nothing"),
    ],
)
def test_lb_spin_says_what_is_wrong_with_lb(tmp_path, folder, lb_is, said):
    path = bin_dir(tmp_path, tmux=NO_SESSION, **({"lb": lb_is} if lb_is else {}))
    (tmp_path / "registry").write_text(f"app {folder}\n")
    out = subprocess.run(
        ["bash", str(REPO / "local" / "lb-spin"), "app"],
        env={"PATH": path, "HOME": str(tmp_path), "LB_SPIN_REGISTRY": str(tmp_path / "registry")},
        capture_output=True,
        text=True,
    )
    assert out.returncode == 1
    assert said in out.stderr
    assert "launch-check failed (exit " in out.stderr
    assert "try again later" not in out.stderr
    assert "new-session" not in (tmp_path / "ran").read_text()


@pytest.mark.parametrize("may", [True, False, None])
def test_bootstrap(tmp_path, may):
    """None: a checkout with no venv yet, where no server has run."""
    top = tmp_path / "checkout"
    (top / "scripts").mkdir(parents=True)
    (top / "scripts" / "check-node.sh").write_text("")
    shutil.copy(REPO / "bootstrap.sh", top)
    path = bin_dir(tmp_path, tmux=NO_SESSION, **dict.fromkeys(("git", "uv", "node", "lb"), ""))
    if may is not None:
        python = top / "backend" / ".venv" / "bin" / "python"
        python.parent.mkdir(parents=True)
        refuse = "" if may else '[ "$3" = launch-check ] && { echo not now; exit 1; }'
        python.write_text(f'#!/bin/bash\necho "python $*" >> "{tmp_path}/ran"\n{refuse}\nexit 0\n')
        python.chmod(0o755)
    out = subprocess.run(
        ["bash", str(top / "bootstrap.sh"), "--no-browser"],
        env={"PATH": path, "HOME": str(tmp_path)},
        capture_output=True,
        text=True,
    )
    assert out.returncode == 0, out.stderr
    ran = (tmp_path / "ran").read_text().splitlines()
    typed = next(line for line in ran if "send-keys -t lumbergh:claude" in line)
    assert ("--continue" in typed) is (may is not False)
    assert typed.endswith("claude Enter")
    assert (f"python -m lumbergh.agent_cli.main launch-check {top}" in ran) is (may is not None)
    assert ("Starting a new Claude conversation: not now" in out.stdout) is (may is False)


def test_the_agent_token_opens_the_check():
    from lumbergh import auth

    assert auth._agent_token_covers("/api/review/launch-check")
    assert not auth._agent_token_covers("/api/review/launch-check/x")
