"""No session starts into the loop reviewer's conversation, whichever way it is started."""

import asyncio
import subprocess
import types

import pytest
from fastapi import HTTPException

from lumbergh import agent_restart, review, review_memory, session_manager
from lumbergh.idle_detector import SessionState
from lumbergh.idle_monitor import idle_monitor
from lumbergh.routers import sessions


@pytest.fixture
def world(tmp_path, monkeypatch):
    """Session ``s`` in a repo, alive and idle; ``ran`` is every command and typed line."""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    w = types.SimpleNamespace(root=review.review_root(str(tmp_path)), dir=tmp_path, ran=[])
    w.meta = {"workdir": str(tmp_path), "agent_provider": "claude-code"}
    w.live = {"s": {}}

    def run(cmd, **_kw):
        w.ran.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    async def restart(_ref, cmd):
        w.ran.append(["restart", cmd])

    monkeypatch.setattr(
        sessions, "subprocess", types.SimpleNamespace(run=run, SubprocessError=OSError)
    )
    monkeypatch.setattr(sessions, "get_live_sessions", lambda: w.live)
    monkeypatch.setattr(sessions, "get_stored_sessions", lambda: {"s": w.meta})
    monkeypatch.setattr(sessions, "_kill_pane_children", lambda pid: w.ran.append(["kill", pid]))
    monkeypatch.setattr(sessions, "_get_pane_pid", lambda _n: "1")
    monkeypatch.setattr(sessions.schedules, "summary", lambda _n: [])
    monkeypatch.setattr(idle_monitor, "get_state", lambda _n: SessionState.IDLE)
    monkeypatch.setattr(agent_restart, "restart_agent", restart)
    yield w
    review_memory._reviewing.clear()
    review_memory._launching.clear()


def reset(_w):
    asyncio.run(sessions.reset_session("s"))


def resume(_w):
    asyncio.run(sessions.resume_session("s"))


def resume_dead(w):
    w.live = {}
    asyncio.run(sessions.resume_session("s"))


def restart_agent(_w):
    asyncio.run(sessions.restart_agent("s"))


def restore(w):
    sessions.recreate_tmux_session("s", w.dir, w.meta)


def create(w):
    w.live = {}
    sessions.create_session(sessions.CreateSessionRequest(name="new", workdir=str(w.dir)))


def window(w):
    sessions.create_tmux_window("s", "w", w.dir)


ROUTES = [reset, resume, resume_dead, restart_agent, restore, create, window]


@pytest.mark.parametrize("route", ROUTES)
def test_refused_and_nothing_touched_while_the_reviewer_is_there(world, route):
    review_memory._reviewing.add(world.root)
    with pytest.raises(HTTPException) as e:
        route(world)
    assert e.value.status_code == 409
    assert "reviewer is at work" in e.value.detail
    assert world.ran == []


@pytest.mark.parametrize("route", ROUTES)
def test_otherwise_it_starts_and_a_review_waits_for_it(world, route):
    route(world)
    assert any("claude --continue" in str(cmd) for cmd in world.ran)
    assert world.root in review_memory._launching


def test_a_restore_outside_a_request_says_why(world):
    review_memory._reviewing.add(world.root)
    with pytest.raises(ValueError, match="reviewer is at work"):
        session_manager._recreate_lost_session("s", world.dir, world.meta)


@pytest.mark.parametrize(
    "command", ["claude", "agy --continue", "claude --resume x --fork-session"]
)
def test_one_that_does_not_take_the_newest_claude_conversation_may_start(world, command):
    review_memory._reviewing.add(world.root)
    sessions._check_launch(world.dir, command)


def test_a_guarded_pr_session_is_checked_too(world):
    review_memory._reviewing.add(world.root)
    with pytest.raises(HTTPException):
        sessions._check_launch(world.dir, "claude --settings '/a b.json' --continue || claude")


def test_a_review_begins_only_when_a_starting_session_has_its_conversation(world, monkeypatch):
    clock = [100.0]
    slept = []

    def sleep(s):
        slept.append(s)
        clock[0] += s

    fake = types.SimpleNamespace(monotonic=lambda: clock[0], sleep=sleep)
    monkeypatch.setattr(review_memory, "time", fake)
    assert review_memory.may_launch(str(world.dir))
    review_memory._take_turn(world.root)
    assert sum(slept) == pytest.approx(review_memory.LAUNCH_SECONDS)
    assert not review_memory.may_launch(str(world.dir))
